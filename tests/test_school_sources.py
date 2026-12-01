"""Real calendar failure modes: local clocks, pagination, repeats, and outages."""
import datetime as dt
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'lib'))
from umd_scrape import common, scrape
from umd_scrape.sources import school_sites as schools
from umd_scrape.sources import umd_component as components

ET = ZoneInfo('America/New_York')
LO = dt.datetime(2030, 12, 1, tzinfo=ET)
HI = dt.datetime(2031, 12, 1, tzinfo=ET)


class Dates(unittest.TestCase):
    def test_evening_range_and_missing_end(self):
        start, end, all_day, estimated = schools.span('December 1, 2030 5:00 pm - 6:30 pm')
        self.assertEqual((start, end), ('2030-12-01T17:00:00-05:00', '2030-12-01T18:30:00-05:00'))
        self.assertFalse(all_day)
        self.assertEqual(estimated, [])
        self.assertEqual(schools.span('December 1, 2030 9 a.m.')[3], ['end'])

    def test_date_only_is_not_an_invented_noon(self):
        start, end, all_day, estimated = schools.span('December 1, 2030')
        self.assertEqual((start, end, all_day), ('2030-12-01', '2030-12-02', True))
        self.assertEqual(estimated, ['start', 'end'])
        self.assertEqual(schools.span('December 1, 2030 All day')[3], [])

    def test_no_year_or_date_is_never_guessed(self):
        with self.assertRaises(ValueError):
            schools.span('December 1, Room 3301')

    def test_overnight_and_multidate_are_distinct(self):
        self.assertEqual(schools.span('December 1, 2030 11 pm - 1 am')[1], '2030-12-02T01:00:00-05:00')
        self.assertEqual(schools.span('December 1, 2030 2 pm - December 3, 2030 4 pm')[1], '2030-12-03T16:00:00-05:00')

    def test_smith_uses_visible_local_clock_over_bogus_z(self):
        html = '<h1>Forum</h1><div class="date-recur-date"><time datetime="2030-12-01T12:00:00Z">December 1, 2030 12:00 PM</time> to <time datetime="2030-12-01T13:00:00Z">1:00 PM EST</time></div>'
        c = schools.detail('smith', 'https://example.test/events/forum', html, 'School')
        self.assertEqual(c['start'], '2030-12-01T12:00:00-05:00')

    def test_engineering_export_preserves_exact_end(self):
        html = '<div class="engr-event"><h3 itemprop="name">Forum</h3><p>December 1, 2030<br>5 pm<br><span itemprop="location">Online</span></p><a href="https://google.com/calendar?dates=20301201T220000Z/20301202T000000Z">Calendar</a></div>'
        c = schools.detail('engineering', 'https://example.test/event/1/forum', html, 'School')
        self.assertEqual(c['end'], '2030-12-01T19:00:00-05:00')
        self.assertEqual(c['estimated'], [])

    def test_new_component_time_slot_replaces_placeholder(self):
        html = '<umd-element-event><h2 slot="headline">Forum</h2><div slot="start-date-iso">2030-12-01T12:00:00</div><div slot="end-date-iso">2030-12-01T12:00:00</div><div slot="text"><span class="umd-event-time__text">6 - 8 p.m.</span></div></umd-element-event>'
        row = components._parse_list(html, {'base':'https://example.test/', 'prefix':'architecture'})[0]
        self.assertEqual((row['start'].hour, row['end'].hour), (18, 20))


class Sources(unittest.TestCase):
    def test_arhu_keeps_recurring_occurrences_and_uses_current_local_fields(self):
        base = {'title':'<a href="/events/concert">Concert</a>', 'date_start_old':'2030-11-01 12:00:00',
                'date_end_old':'2030-12-08 15:00:00 -05:00', 'date_time_end':'12pm - 1pm'}
        rows = [{**base,'date_start':f'2030-12-{d:02} 12:00:00','date_end':f'2030-12-{d:02} 13:00:00 -0500'} for d in [1,8]]
        c = schools.arhu_rows(rows)
        self.assertNotEqual(c[0]['key'], c[1]['key'])
        self.assertEqual(c[1]['start'], '2030-12-08T12:00:00-05:00')
        self.assertEqual(c[1]['end'], '2030-12-08T13:00:00-05:00')

    def test_api_reads_every_page(self):
        responses = ['{"rows":[{"x":1}],"pager":{"total_items":2}}', '{"rows":[{"x":2}],"pager":{"total_items":2}}']
        with patch.object(schools, 'get', side_effect=responses) as read, patch.object(schools, 'arhu_rows', side_effect=lambda x:x):
            events = schools.api_site('arhu', {'url':'https://example.test/api'}, LO, HI)
        self.assertEqual(len(events), 2)
        self.assertIn('page=1', read.call_args[0][0])

    def test_failure_keeps_last_success_and_marks_source_incomplete(self):
        c = common.make_candidate(key='spp:1',title='Forum',start='2030-12-01T17:00:00-05:00',end='2030-12-01T18:00:00-05:00',source='spp')
        with tempfile.TemporaryDirectory() as d, patch.object(common,'STATE_DIR',pathlib.Path(d)):
            cfg = {'school_sites':{'spp':{'kind':'html','url':'https://example.test','host':'School'}}}
            with patch.object(schools,'html_site',return_value=[c]):
                self.assertEqual(schools.collect(cfg,LO,HI), ([c], []))
            with patch.object(schools,'html_site',side_effect=RuntimeError('outage')):
                events, errors = schools.collect(cfg,LO,HI)
            self.assertEqual(events, [c])
            self.assertEqual(errors[0]['source'], 'spp')

    def test_default_feeds_and_html_sources_remain_configurable(self):
        cfg = scrape.default_config()
        self.assertIn('spp',cfg['school_sites'])
        self.assertEqual(cfg['ics_sources']['libraries']['role'],'include')
        self.assertIn('journalism',components.SITES)


class AdditionalSchedules(unittest.TestCase):
    def test_source_failure_keeps_other_new_events(self):
        html = '<article><div class="event__title"><a href="/events/good">Good</a><a href="/events/bad">Bad</a></div></article>'
        event = common.make_candidate(key='spp:good', title='Good',start='2030-12-01T17:00:00-05:00',end='2030-12-01T18:00:00-05:00',source='spp')
        issues = []
        with patch.object(schools,'pages',return_value=[html]), patch.object(schools,'get',side_effect=['body',RuntimeError('outage')]), patch.object(schools,'detail',return_value=event):
            events=schools.html_site('spp', {'url':'https://example.test/events','host':'School'},LO,HI,issues)
        self.assertEqual(events,[event])
        self.assertEqual(len(issues),1)

    def test_arhu_matinee_and_evening_same_day_remain_separate(self):
        rows = [{'title':'<a href="/events/play">Play</a>', 'date_start':f'2030-12-01 {h}:00:00', 'date_end':f'2030-12-01 {h}:50:00 -0500'} for h in [14,19]]
        events=schools.arhu_rows(rows)
        self.assertNotEqual(events[0]['key'],events[1]['key'])

    def test_info_explicit_series_is_not_a_two_week_meeting(self):
        c=common.make_candidate(key='info:series',title='Admin Hour (Recurring Event)',start='2030-11-19T17:00:00-05:00',end='2030-12-03T18:00:00-05:00',source='info')
        body='<div class="eventsingle"><ul><li>November 19th</li><li>December 3rd</li></ul><p>Time: 5pm-6pm</p></div>'
        events=schools.info_occurrences(c,body)
        self.assertEqual(len(events),2)
        self.assertEqual(events[1]['start'],'2030-12-03T17:00:00-05:00')
        self.assertEqual(events[1]['end'],'2030-12-03T18:00:00-05:00')

    def test_public_policy_date_room_and_audience(self):
        body='<h1>Budget Forum</h1><div class="aside__section"><div class="label">Date:</div><div>December 1, 2030</div><div>5 pm - 6:30 pm</div></div><div class="aside__section"><div class="label">Location:</div><div>3301 Thurgood Marshall Hall</div></div><div class="page-content"><p>A public discussion.</p></div><div>Intended Audiences: Undergraduate</div>'
        c=schools.detail('spp','https://example.test/events/forum',body,'School')
        self.assertEqual(c['start'],'2030-12-01T17:00:00-05:00')
        self.assertIn('Room 3301',c['location'])
        self.assertIn('A public discussion.',c['description'])

    def test_research_dates_with_no_clock_are_date_only(self):
        from umd_scrape.sources import prose_schedules
        body='<main><p><strong>December 8, 2030</strong><br>Nature Connection Film Screening<br>Hoff Theater, Stamp Student Union</p></main>'
        events=prose_schedules.research(body,{'url':'https://example.test/events'})
        self.assertEqual(events[0]['start'],'2030-12-08')
        self.assertEqual(set(events[0]['estimated']),{'start','end'})

    def test_recwell_does_not_invent_a_schedule_year(self):
        from umd_scrape.sources import prose_schedules
        body='<table><tbody><tr><td>Golf</td><td>8/1</td><td>8/2</td><td>8/8</td></tr></tbody></table>'
        with self.assertRaises(ValueError):
            prose_schedules.recwell(body,{'url':'https://example.test/events'})


if __name__ == '__main__':
    unittest.main()
