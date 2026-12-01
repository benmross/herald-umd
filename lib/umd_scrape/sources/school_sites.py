"""College calendars that do not syndicate all their events to the central feed.

Read public listings and their detail pages; never treat registration buttons as
calendar entries. Every result still goes through the ordinary campus review.
The per-site last successful result survives transient HTTP or markup failures.
"""
from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import logging
import re
from urllib.parse import urljoin, urlparse, urlencode
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from dateutil.parser import parse as parse_date
from umd_scrape import common
from umd_scrape.common import make_candidate, clean_text
from umd_scrape.sources.umd_component import parse_time_range

log = logging.getLogger('umd-sync.schools')
ET = ZoneInfo('America/New_York')
MONTHS = r'(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)'
DATE = re.compile(r'\b' + MONTHS + r'\.?\s+\d{1,2},?\s+\d{4}\b', re.I)
CLOCK = re.compile(r'\b(?:\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)|noon|midnight)\b', re.I)
MAX_PAGES = 24


def soup(text):
    return BeautifulSoup(text, 'lxml')


def text(el):
    return html_lib.unescape(el.get_text(' ', strip=True)) if el else ''


def span(value):
    """Explicit English date(s) and clocks, with missing clocks flagged.

    Never infer a year, or interpret a day/room number as a time. Date-only
    listings remain date-only. A missing end is a marked display estimate.
    """
    value = html_lib.unescape(value).replace('\xa0', ' ')
    dates = list(DATE.finditer(value))
    if not dates:
        raise ValueError('no explicit event date')
    first = parse_date(dates[0].group()).date()
    last = parse_date(dates[-1].group()).date()
    tail = value[dates[0].end():dates[1].start() if len(dates) > 1 else len(value)]
    if not CLOCK.search(tail):
        estimated = [] if re.search(r'all.day', value, re.I) else ['start', 'end']
        return first.isoformat(), (last + dt.timedelta(days=1)).isoformat(), True, estimated
    start, end = parse_time_range(tail, first)
    estimated = []
    if len(dates) > 1:
        last_tail = value[dates[-1].end():]
        if CLOCK.search(last_tail):
            end = parse_time_range(last_tail, last)[0]
        else:
            end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), tzinfo=ET)
            estimated.append('end')
    elif not re.search(r'(?:to|[-–—])\s*\d', tail, re.I):
        estimated.append('end')
    if end <= start:
        raise ValueError('end precedes start')
    return start.isoformat(), end.isoformat(), False, estimated


def get(url, name):
    body, _ = common.fetch(url, name, retries=1)
    if body is None:
        raise RuntimeError(f'could not read {url}')
    return body


def candidate(name, url, title, dates, *, location='', description='', host='', categories=''):
    start, end, all_day, estimated = span(dates)
    return make_candidate(key=f'{name}:{urlparse(url).path.rstrip("/")}', title=title,
                          start=start, end=end, all_day=all_day, estimated=estimated,
                          source=name, url=url, location=location, description=description,
                          host=host, category_hint=categories,
                          status='cancelled' if re.match(r'cancel[le]+d\b', title, re.I) else 'confirmed')


def detail(name, url, body, host):
    s = soup(body)
    if name == 'spp':
        fields = {}
        for section in s.select('.aside__section'):
            label = section.select_one('.label')
            if label:
                fields[text(label).rstrip(':').lower()] = text(section).removeprefix(text(label)).strip()
        location = fields.get('location', '')
        m = re.fullmatch(r'(\d+)\s+Thurgood Marshall Hall', location)
        if m:
            location = 'Thurgood Marshall Hall, 7805 Regents Drive, College Park, MD 20742, Room ' + m[1]
        desc = text(s.select_one('.page-content, .wysiwyg, .editor-content, .editor'))
        # Audience is source evidence for the reviewer, not a collector filter.
        audience = next((text(x.find_parent('ul') or x.parent) for x in s.find_all(string=re.compile('Intended Audiences', re.I))), '')
        return candidate(name, url, text(s.select_one('h1')), fields.get('date', ''),
                         location=location, description=(audience + '\n' + desc).strip(), host=host, categories=audience)
    if name == 'engineering':
        block = s.select_one('.engr-event')
        if block is None:
            raise ValueError('missing engineering Event markup')
        title = text(block.select_one('[itemprop="name"]'))
        first = block.find('p')
        # Published Add-to-Google-Calendar links carry exact UTC end times even
        # when the visible heading publishes only a start.
        from urllib.parse import parse_qs
        link = block.select_one('a[href*="dates="]')
        c = candidate(name, url, title, text(first), location=text(block.select_one('[itemprop="location"]')),
                      description=(text(block.select_one('.meta--tag')) + '\n' + text(block)).strip(), host=host, categories=text(block.select_one('.meta--tag')))
        if link:
            raw = parse_qs(urlparse(link['href']).query).get('dates', [''])[0].split('/')
            if len(raw) == 2 and all(re.fullmatch(r'\d{8}T\d{6}Z', x) for x in raw):
                c['start'], c['end'] = [dt.datetime.strptime(x, '%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).astimezone(ET).isoformat() for x in raw]
                c['estimated'] = []
        return c
    if name == 'bsos':
        when = next((x.parent.parent for x in s.select('strong') if text(x).lower() == 'when:'), None)
        where = next((x.parent.parent for x in s.select('strong') if text(x).lower() == 'where:'), None)
        return candidate(name, url, text(s.select_one('h1')), text(when),
                         location=re.sub(r'^Where:\s*', '', text(where)),
                         description=text(s.select_one('.field--name-body, .content-body, .event-body')) or '\n'.join(text(p) for p in s.select('main p')),
                         host=host)
    if name == 'smith':
        block = s.select_one('.date-recur-date')
        # The site's datetime attributes incorrectly append Z to local times.
        # Its human-readable date explicitly says EST/EDT, so parse that.
        date = text(block)
        location = ''
        for label in s.select('p.label'):
            if text(label).lower() == 'location':
                location = text(label.parent).removeprefix(text(label)).strip()
        return candidate(name, url, text(s.select_one('h1')), date, location=location,
                         description=text(s.select_one('.event-description, .field--name-body, .editor-content')),
                         host=host)
    if name == 'info':
        block = s.select_one('.eventsingle')
        when = next((text(p) for p in block.select('p') if text(p).startswith('Date/Time:')), '')
        location = next((text(p).removeprefix('Location:').strip() for p in block.select('p') if text(p).startswith('Location:')), '')
        return candidate(name, url, text(block.select_one('h1')), when, location=location,
                         description=text(block.select_one('.col-8')), host=host)
    raise ValueError(f'unknown detail parser {name}')


def pages(name, spec):
    """List pages, including pagination and SPP's year of month navigation."""
    root = spec['url']
    first = get(root, name)
    yield first
    if name == 'spp':
        s = soup(first)
        settings = s.select_one('script[data-drupal-selector="drupal-settings-json"]')
        views = json.loads(settings.string)['views']['ajaxViews']
        view = next(v for v in views.values() if v['view_name'] == 'events_search')
        year, month = int(view['view_args'][:4]), int(view['view_args'][4:])
        # Published navigation uses Drupal's read-only AJAX view. Query each
        # month in the configured horizon, including empty months.
        for offset in range(1, min(24, spec.get('months', 13))):
            y, m = divmod(year * 12 + month - 1 + offset, 12)
            args = {**view, 'view_args': f'{y}{m + 1:02}'}
            response = json.loads(get(urljoin(root, '/views/ajax') + '?' + urlencode(args), name))
            yield next(x['data'] for x in response if x.get('command') == 'insert' and 'month-nav' in str(x.get('data', '')))
        return
    seen, current = {root}, first
    for _ in range(MAX_PAGES - 1):
        s = soup(current)
        nxt = s.select_one('a[rel="next"], li.pager__item--next a, .next.page-numbers')
        if nxt is None:
            return
        url = urljoin(root, nxt['href'])
        if url in seen or urlparse(url).netloc != urlparse(root).netloc:
            raise ValueError('invalid or repeated pagination')
        seen.add(url)
        current = get(url, name)
        yield current
    raise ValueError('listing pagination exceeded safety bound')


def html_site(name, spec, lo, hi, issues=None):
    issues = [] if issues is None else issues
    out, seen = [], set()
    iterator = iter(pages(name, spec))
    while True:
        try:
            page = next(iterator)
        except StopIteration:
            break
        except Exception as exc:
            issues.append(str(exc))
            break
        s = soup(page)
        if name == 'education':
            blocks = s.select('article.node--type-event')
            for block in blocks:
                link = block.select_one('.node__teaser__title a')
                stamps = [x['datetime'] for x in block.select('.node__date time[datetime]')]
                if not link or not stamps:
                    raise ValueError('education listing lost title or date markup')
                start, end = stamps[0], stamps[-1]
                all_day = len(start) == 10
                estimated = []
                if all_day:
                    end = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
                elif start == end:
                    end = (dt.datetime.fromisoformat(start) + dt.timedelta(hours=1)).isoformat()
                    estimated = ['end']
                url = urljoin(spec['url'], link['href'])
                out.append(make_candidate(key=f'{name}:{urlparse(url).path}:{start}',
                    title=text(link), start=start, end=end, all_day=all_day, estimated=estimated,
                    source=name, url=url, host=spec['host'], location=text(block.select_one('.node__location')),
                    description=text(block.select_one('.field--name-body'))))
            if not blocks and not s.select_one('.view-empty'):
                raise ValueError('education event view markup missing')
            continue
        selectors = {'spp':'.event__title a', 'engineering':'main a[href^="/event/"]',
                     'bsos':'a.event-card', 'smith':'a.fancy-link[href^="/events/"]',
                     'info':'.eventslandinglist h2 a'}
        links = s.select(selectors[name])
        # Empty future SPP months are valid; a missing main page layout is not.
        if not links and name != 'spp':
            raise ValueError(f'{name} listing markup missing or empty')
        for link in links:
            url = urljoin(spec['url'], link['href']).rstrip('/')
            if urlparse(url).scheme not in {'http', 'https'} or urlparse(url).netloc != urlparse(spec['url']).netloc:
                issues.append(f'event link outside configured source: {url}')
                continue
            # Engineering repeats each event with several decorative slug variants.
            identity = re.sub(r'(/event/\d+)/.*', r'\1', url) if name == 'engineering' else url
            if identity in seen:
                continue
            seen.add(identity)
            try:
                body = get(url, name)
                c = detail(name, url, body, spec['host'])
            except Exception as exc:
                issues.append(f'{url}: {exc}')
                continue
            occurrences = info_occurrences(c, body) if name == 'info' else [c]
            for occurrence in occurrences:
                when = dt.datetime.fromisoformat(occurrence['start'])
                if when.tzinfo is None:
                    when = when.replace(tzinfo=ET)
                if lo <= when < hi:
                    out.append(occurrence)
    return out


def info_occurrences(c, body):
    """Expand an explicitly enumerated series, rather than a weeks-long meeting."""
    if 'recurring' not in c['title'].lower():
        return [c]
    block = soup(body).select_one('.eventsingle')
    date_items = []
    for li in block.select('li'):
        value = text(li)
        if re.fullmatch(MONTHS + r'\.?\s+\d{1,2}(?:st|nd|rd|th)?', value, re.I):
            date_items.append(re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', value))
    time_line = next((text(p).removeprefix('Time:').strip() for p in block.select('p') if text(p).startswith('Time:')), '')
    if not date_items or not CLOCK.search(time_line):
        # Keep uncertainty visible to the reviewer if a series is not enumerated.
        return [{**c, 'estimated': sorted(set(c['estimated']) | {'start', 'end'})}]
    first, last = dt.datetime.fromisoformat(c['start']), dt.datetime.fromisoformat(c['end'])
    out = []
    for day in date_items:
        month = parse_date(day + ' 2000').month
        year = last.year if month < first.month and last.year > first.year else first.year
        start, end, all_day, estimated = span(f'{day}, {year} {time_line}')
        out.append({**c, 'key': c['key'] + ':' + start[:10], 'start': start, 'end': end,
                    'all_day': all_day, 'estimated': estimated})
    return out


def arhu_rows(rows):
    out = []
    for r in rows:
        title = soup(r['title']).find('a')
        start = parse_date(r['date_start']).replace(tzinfo=ET)
        end = parse_date(r['date_end']).astimezone(ET)
        url = urljoin('https://arhu.umd.edu', title['href'])
        all_day = 'all day' in r.get('date_time_end', '').lower()
        out.append(make_candidate(key=f'arhu:{urlparse(url).path}:{start.isoformat()}',
            title=text(title), start=start.date().isoformat() if all_day else start.isoformat(),
            end=(end.date() + dt.timedelta(days=1)).isoformat() if all_day else end.isoformat(),
            all_day=all_day, source='arhu', url=url,
            location=', '.join(filter(None, [r.get('location_building'), r.get('field_location_other'), r.get('location_room')])),
            host=r.get('unit', ''), description=html_lib.unescape(r.get('teaser', '')),
            category_hint=r.get('event_category', ''),
            status='cancelled' if re.match(r'cancel', text(title), re.I) else 'confirmed'))
    return out


def agnr_rows(rows):
    out = []
    for r in rows:
        d = r['date']; all_day = d.get('all_day') == '1'
        missing = not d['start'].get('time')
        all_day = all_day or missing
        if all_day:
            start = d['start']['date']
            end = (dt.date.fromisoformat(d['end']['date']) + dt.timedelta(days=1)).isoformat()
        else:
            start = parse_date(d['start']['date'] + ' ' + d['start']['time']).replace(tzinfo=ET).isoformat()
            end = parse_date(d['end']['date'] + ' ' + d['end']['time']).replace(tzinfo=ET).isoformat() if d['end'].get('time') else (dt.datetime.fromisoformat(start) + dt.timedelta(hours=1)).isoformat()
        estimated = ['start', 'end'] if missing and d.get('all_day') != '1' else []
        if not all_day and not d['end'].get('time'):
            estimated = ['end']
        out.append(make_candidate(key=f'agnr:{r["event_id"]}:{r["date_id"]}', title=r['title'],
            start=start, end=end, all_day=all_day, estimated=estimated,
            source='agnr', url=r['url'], location=r.get('location') or '',
            host='College of Agriculture and Natural Resources',
            description=clean_text(r.get('description') or r.get('summary', '')),
            category_hint=', '.join(c['name'] for c in r.get('category', []))))
    return out


def api_site(name, spec, lo, hi):
    out = []
    for page in range(MAX_PAGES):
        if name == 'arhu':
            params = {'_format':'json', 'date_range_start[value]':lo.strftime('%Y-%m-%d 00:00:00'), 'page':page}
            data = json.loads(get(spec['url'] + '?' + urlencode(params), name))
            rows = data['rows']; out += arhu_rows(rows)
            if len(out) >= int(data['pager']['total_items']):
                return out
        else:
            params = {'range_start':page * 100, 'range_total':100, 'start_date':lo.date().isoformat()}
            data = json.loads(get(spec['url'] + '?' + urlencode(params), name))
            rows = data['data']; out += agnr_rows(rows)
            if len(out) >= int(data['query']['total']):
                return out
        if not rows:
            raise ValueError('API pagination ended before advertised total')
    raise ValueError('API pagination exceeded safety bound')


def collect(cfg, window_start, window_end, known_keys=()):
    out, errors = [], []
    for name, spec in cfg.get('school_sites', {}).items():
        if spec.get('enabled', True) is False:
            continue
        cache = common.STATE_DIR / f'school-{name}-last-good.json'
        issues = []
        try:
            if spec['kind'] == 'prose':
                from umd_scrape.sources import prose_schedules
                events = prose_schedules.collect_site(name, spec)
            elif spec['kind'] == 'api':
                events = api_site(name, spec, window_start, window_end)
            else:
                spec = {**spec, 'months': (window_end.year-window_start.year)*12+window_end.month-window_start.month+1}
                events = html_site(name, spec, window_start, window_end, issues)
            if issues:
                previous = {c['key']: c for c in common.load_json(cache, [])}
                previous.update({c['key']: c for c in events})
                events = list(previous.values())
                errors.append({'source': name, 'error': '; '.join(issues)[:400]})
                log.warning('[%s] %d incomplete pages; keeping successful listings', name, len(issues))
            common.save_json(cache, events)
        except Exception as exc:
            log.error('[%s] source incomplete: %s; retaining last good events', name, exc)
            errors.append({'source':name, 'error':str(exc)[:400]})
            events = common.load_json(cache, [])
        for c in events:
            when = dt.datetime.fromisoformat(c['start'])
            if when.tzinfo is None:
                when = when.replace(tzinfo=ET)
            if window_start <= when < window_end:
                out.append(c)
        log.info('[%s] %d candidates', name, len(events))
    return out, errors
