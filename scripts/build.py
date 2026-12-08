"""Build crawlable event pages, their sitemap and a no-JavaScript directory."""
import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'public'
ROOT = Path(tempfile.mkdtemp(prefix='notts-build-',dir=PROJECT))
for name in ('CNAME','app.js','assets','index.html','robots.txt','style.css'):
    path = SOURCE / name
    if path.is_dir():
        shutil.copytree(path, ROOT / name)
    else:
        shutil.copy2(path, ROOT / name)
BASE = 'https://whatsonnotts.com/'
data = json.loads((SOURCE / 'data.json').read_text())
groups = {o['id']: o for o in data['organisers']}
today = datetime.now(ZoneInfo("Europe/London")).date()
for oid, evidence in json.loads((PROJECT / 'sources/social.json').read_text()).items():
    group = groups.get(oid)
    if group:
        if not group.get('instagram') or group['instagram'] == evidence.get('replacesInstagram'):
            group['instagram'] = evidence['instagram']
        if evidence['lastActivity'] > group.get('lastActivity', ''):
            group.update(lastActivity=evidence['lastActivity'], lastActivityUrl=evidence['lastActivityUrl'])
# Keep feed times immutable while multiple organiser notices enrich the same slot.
imported_slots = {}
original_times = {id(event): event['time'] for event in data['events']}
previous_slots = {}
for event in data['events']:
    imported_slots.setdefault((event['url'], event['date'], event['time']), []).append(event)
for notice in json.loads((PROJECT / 'sources/announcements.json').read_text()):
    current = (notice.get('endDate') or notice['date']) >= today.isoformat()
    aliases = set()
    if 'previousTime' in notice:
        aliases.add((notice['organiser'], notice['url'], notice.pop('previousTime'), notice.get('occurrenceId')))
    if notice.get('wasStandalone'):
        aliases.add((notice['organiser'], notice['url'], notice['time'], notice.get('occurrenceId')))
    if 'listingUrl' in notice:
        key = (notice['listingUrl'], notice['date'])
        matches = imported_slots.get((*key, notice['listedTime']), [])
        corrects_time = notice.get('correctsListedTime') and notice.get('time') and notice['time'] != notice['listedTime']
        if corrects_time and matches and (*key, notice['time']) in imported_slots:
            # Enrich the confirmed performance and keep the other slot distinct.
            matches = imported_slots[(*key, notice['time'])]
        if not matches and (not notice['listedTime'] or corrects_time) and notice.get('time'):
            matches = imported_slots.get((*key, notice['time']), [])
            if not corrects_time:
                for event in matches:
                    original_times[id(event)] = notice['listedTime']
        for event in matches:
            if corrects_time:
                # A live page for another performance takes precedence over this alias.
                previous_slots.setdefault(id(event), set()).add((event['organiser'], event['url'], notice['listedTime'], event.get('occurrenceId')))
                event['time'] = notice['time']
                original_times[id(event)] = notice['time']
            if notice['title'] != event['title']:
                titles = event.setdefault('announcementTitles', [])
                if notice['title'] not in titles:
                    titles.append(notice['title'])
            if aliases:
                previous_slots.setdefault(id(event), set()).update(aliases)
            if event.get('venue') in ('External Venue', 'It is not a booking form - email reception to book') and notice.get('venue'):
                event['venue'] = notice['venue']
            for field in ('time', 'venue', 'endDate', 'endTime'):
                if notice.get(field) and not event.get(field):
                    event[field] = notice[field]
            hosts = {notice['organiser'], *notice.get('cohosts', []), *event.get('cohosts', [])}
            event['cohosts'] = sorted(hosts - {event['organiser']})
            event['tags'] = sorted(set(event['tags']).union(notice.get('tags', [])))
            event['announcementUrl'] = notice['url']
        # Supplements describe existing bookings. A withdrawn or rescheduled slot
        # must not be recreated at its old time from an earlier social post.
        if current:
            continue
    if current and notice['organiser'] in groups:
        if aliases:
            previous_slots[id(notice)] = aliases
        data['events'].append(notice)
    elif notice['date'] < today.isoformat():
        for oid in [notice['organiser'], *notice.get('cohosts', [])]:
            if oid in groups and notice['date'] > groups[oid].get('lastActivity', ''):
                groups[oid].update(lastActivity=notice['date'], lastActivityUrl=notice['url'])
for avatar in (ROOT / 'assets/groups').glob('*.png'):
    organiser = groups.get(avatar.stem)
    if organiser:
        organiser['logo'] = str(avatar.relative_to(ROOT))

# Real logos only: University-run organisers get the UoN crest, the SU gets its
# own logo, and SU groups that have not uploaded a logo fall back to the SU's.
UON_LOGO = 'assets/logos/uon-crest.svg'
SU_LOGO = 'assets/logos/uonsu.png'
UNIVERSITY_SOURCES = {'careers', 'living', 'university', 'computerscience', 'psychology'}
for organiser in groups.values():
    if organiser['source'] in UNIVERSITY_SOURCES:
        organiser['logo'] = UON_LOGO
    elif organiser['id'] == 'su' or (organiser['source'] == 'union' and not organiser.get('logo')):
        organiser['logo'] = SU_LOGO

def booking_slot(event):
    return (event['organiser'], event['title'].casefold(), event['date'], event['time'])


# SU booking links take precedence when both organisers list the same activity.
su_slots = {booking_slot(e): e for e in data['events'] if e['source'] == 'union' and not e.get('discoveredOnProfile')}
def merge_listing(primary, other):
    if primary is other:
        return
    if id(other) in previous_slots:
        previous_slots.setdefault(id(primary), set()).update(previous_slots[id(other)])
    hosts = set(primary.get('cohosts', [])) | set(other.get('cohosts', [])) | {other['organiser']}
    primary['cohosts'] = sorted(hosts - {primary['organiser']})
    primary['tags'] = sorted(set(primary['tags'] + other.get('tags', [])))
    if other.get('announcementTitles'):
        primary['announcementTitles'] = sorted(set(primary.get('announcementTitles', []) + other['announcementTitles']))
    for field in ('endDate', 'endTime', 'venue', 'announcementUrl'):
        if other.get(field) and not primary.get(field):
            primary[field] = other[field]


def luma_slot(e):
    return (e['url'].replace('https://lu.ma/', 'https://luma.com/').rstrip('/'), e['date'], e['time'])


collective_urls = {luma_slot(e): e
                   for e in data['events'] if e['source'] == 'collective'}
for listing in data['events']:
    key = luma_slot(listing)
    if listing.get('discoveredOnProfile') and key in collective_urls:
        merge_listing(collective_urls[key], listing)
emitted = set()
published = []
collaborators = {'orientalsoc': 'su-555', 'travelsoc': 'su-230'}
for e in data['events']:
    if e['source'] == 'living':
        cohost = next((oid for name, oid in collaborators.items()
                       if name in e['title'].casefold() and oid in groups), None)
        if not cohost:
            continue
        e['organiser'] = cohost
    if e['source'] == 'arts':
        continue
    canonical = collective_urls.get(luma_slot(e))
    if canonical is not None:
        e = canonical
    preferred = su_slots.get(booking_slot(e))
    if preferred is not None and preferred is not e and (e['source'] != 'union' or e.get('discoveredOnProfile')):
        merge_listing(preferred, e)
        continue
    if id(e) in emitted:
        continue
    emitted.add(id(e))
    e.pop('price', None)
    published.append(e)
published.sort(key=lambda e: (e['date'], e['time'], e['title']))
data['events'] = published
# Keep the raw registry complete so a returning group is rediscovered. Use
# dated activity for the public directory, including co-hosts and non-SU feeds.
upcoming = {oid for e in published if (e.get('endDate') or e['date']) >= today.isoformat()
            for oid in [e['organiser'], *e.get('cohosts', [])]}
cutoff = (today - timedelta(days=180)).isoformat()
for o in groups.values():
    o.pop('profileEvents', None)
    o['active'] = (not o['id'].startswith('su-') or o['id'] in upcoming
                   or max(o.get('lastEvent', ''), o.get('lastActivity', '')) >= cutoff)

(ROOT / 'data.json').write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')))
items = []
redirects = {}
pages = ROOT / 'event'
pages.mkdir(exist_ok=True)

def event_slug(organiser, url, day, time, occurrence=None):
    parts = [organiser, url, day, time]
    if occurrence:
        parts.append(occurrence)
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:20]

for e in data['events']:
    if urlsplit(e['url']).scheme not in ('https', 'http'):
        continue
    slug = event_slug(e['organiser'], e['url'], e['date'], original_times.get(id(e), e['time']), e.get('occurrenceId'))
    path = 'event/' + slug + '.html'
    for oid, url, start, occurrence in previous_slots.get(id(e), ()):
        alias = event_slug(oid, url, e['date'], start, occurrence) + '.html'
        redirects[alias] = slug + '.html'
    canonical = BASE + path
    title, date, time, venue = (escape(e[k]) for k in ('title','date','time','venue'))
    schedule = f'{date} {time}'.strip()
    if e.get('endDate') and e['endDate'] != e['date']:
        schedule += ' – ' + escape(f"{e['endDate']} {e.get('endTime', '')}".strip())
    elif e.get('endTime'):
        schedule += '–' + escape(e['endTime'])
    organiser = escape(groups[e['organiser']]['name'])
    source = escape(e['url'], quote=True)
    action = 'Society website ↗' if e['source'] == 'announcement' and e['url'] == groups[e['organiser']]['url'] else 'Event details &amp; booking ↗'
    announcement_link = ''
    post = e.get('announcementUrl', '')
    if post != e['url'] and urlsplit(post).scheme in ('http', 'https'):
        announcement_link = f'<p><a href="{escape(post, quote=True)}">Organiser announcement ↗</a></p>'
    tags = ' · '.join(escape(t) for t in e['tags'])
    description = f'{organiser} · {schedule} · {venue}'
    (ROOT / path).write_text(f'''<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} · What’s On Notts</title><meta name="description" content="{description}"><link rel="canonical" href="{canonical}"><link rel="stylesheet" href="../style.css"><link rel="icon" href="../assets/profile.png?v=goose"></head><body><main class="detail"><a class="brand" href="../"><img src="../assets/profile.png?v=goose" alt="">What’s On Notts</a><p class="time">{schedule}</p><h1>{title}</h1><p>{organiser}</p><p>{venue}</p><p class="meta">{tags}</p><a class="book" href="{source}">{action}</a>{announcement_link}</main></body></html>''')
    items.append((path, f'{date} · {title}'))
for alias, destination in redirects.items():
    alias_path = pages / alias
    if not alias_path.exists():
        alias_path.write_text(f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={destination}"><link rel="canonical" href="{BASE}event/{destination}"><title>Event details</title><a href="{destination}">View event details</a>')
(ROOT / 'events.html').write_text('<!doctype html><html lang="en-GB"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="style.css"><link rel="icon" href="assets/profile.png?v=goose"><title>Event directory · What’s On Notts</title><main class="detail"><a href="./">← Campus events</a><h1>Event directory</h1><ul class="directory-list">'+''.join(f'<li><a href="{p}">{t}</a></li>' for p,t in items)+'</ul></main></html>')
(ROOT / 'sitemap.xml').write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+''.join(f'<url><loc>{BASE}{p}</loc></url>' for p in ['', 'events.html']+[p for p,_ in items])+'</urlset>')

output = PROJECT / 'dist'
if output.exists():
    shutil.rmtree(output)
ROOT.rename(output)
