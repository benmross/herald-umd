"""Date-led Research notices and RecWell's explicitly year-labelled sports tables.

These are public event listings, not the student's deadlines or registrations.
Dates with no clock stay date-only and are marked as uncertain for review.
"""
import datetime as dt
import hashlib
import re

from umd_scrape.sources.school_sites import soup, text, span, DATE, get
from umd_scrape.common import make_candidate


def research(body, spec):
    s = soup(body)
    main = s.select_one('main') or s
    out = []
    # The page mixes paragraphs, divs and old font tags. Standalone published
    # date strings define notices; paragraph tags do not reliably do so.
    strings = list(main.stripped_strings)
    starts = [i for i, value in enumerate(strings) if DATE.fullmatch(value.strip(' :'))]
    for ordinal, i in enumerate(starts):
        date = strings[i].strip(' :')
        stop = starts[ordinal + 1] if ordinal + 1 < len(starts) else len(strings)
        lines = [x.strip() for x in strings[i + 1:stop] if x.strip() and not re.fullmatch(r'20\d{2}', x.strip())]
        if not lines:
            continue
        title = lines[0]
        for continuation in lines[1:3]:
            if len(title) >= 65:
                break
            title += ' ' + continuation
        title = title[:220]
        clock = next((x for x in lines if re.search(r'\d\s*(?:[ap]\.?m\.?|:\d\d)', x, re.I)), '')
        start, end, all_day, estimated = span(date + ' ' + clock)
        key = hashlib.sha256(title.encode()).hexdigest()[:12]
        from umd_scrape.sources.umd_component import _looks_like_location
        location = next((x for x in lines if _looks_like_location(x)), '')
        out.append(make_candidate(key=f'research:{start[:10]}:{key}', title=title,
            start=start, end=end, all_day=all_day, estimated=estimated,
            source='research', url=spec['url'], host='Division of Research',
            location=location, description='\n'.join(lines)))
    if not out:
        raise ValueError('no date-led Research notices found')
    return out


def recwell(body, spec):
    s = soup(body)
    out = []
    for table in s.select('table'):
        tab = table.find_parent(attrs={'data-title': re.compile(r'(?:Fall|Spring|Summer)\s+20\d{2}')})
        label = tab.get('data-title') if tab else table.find_previous(string=re.compile(r'\b(?:Fall|Spring|Summer)\s+20\d{2}\b'))
        if not label:
            raise ValueError('sports table has no explicit season/year')
        year = re.search(r'20\d{2}', str(label))[0]
        for row in table.select('tbody tr'):
            cells = row.select('td')
            if len(cells) != 4:
                continue
            values = [text(c.select_one('.tablesaw-cell-content') or c) for c in cells]
            title, _, registration_end, play = values
            match = re.fullmatch(r'(\d{1,2})/(\d{1,2})', play.strip())
            if not match:
                continue  # Complex ranges require a published year on each endpoint.
            day = dt.date(int(year), int(match[1]), int(match[2]))
            out.append(make_candidate(key=f'recwell:{day}:{re.sub(r"[^a-z0-9]+", "-", title.lower())}',
                title='Intramural ' + title + ': play begins', start=day.isoformat(),
                end=(day + dt.timedelta(days=1)).isoformat(), all_day=True,
                estimated=['start','end'], source='recwell', url=spec['url'], host='University Recreation and Wellness',
                description=f'Published {label.strip()} intramural schedule. Play begins {play}; registration closes {registration_end}. Time and location not published in this table.'))
    if not s.select('table'):
        raise ValueError('sports schedule tables missing')
    return out


def collect_site(name, spec):
    body = get(spec['url'], name)
    return research(body, spec) if name == 'research' else recwell(body, spec)
