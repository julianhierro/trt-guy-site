#!/usr/bin/env python3
"""Build the onboarding guide pages at /welcome/<slug>/ from Julian's Google Docs.

The words come straight from the docs. Nothing is rewritten. Re-run this after you
edit a doc and the page picks up the change:

    python3 scripts/build-guides.py            # all guides
    python3 scripts/build-guides.py recovery   # just one

Each doc must be shared as "anyone with the link can view" (the export is fetched
without logging in). Images are downloaded into welcome/<slug>/img/.
"""
import hashlib, html, io, os, re, shutil, subprocess, sys, tempfile, urllib.parse, zipfile
from bs4 import BeautifulSoup, NavigableString, Tag

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'welcome')

# Order = the checklist order (step 1 is the questionnaire, so guides start at step 2).
GUIDES = [
    ('check-in',        'checkin',   '1srNuUxnBqZD6zJ51dZ0dL7D5Lc5RbO_Kboa0PoDuVHk'),
    ('nutrition',       'nutrition', '1QOaApfu03Y7yv7JoH3CQXrBSjk8sZKui5T0Bv11iRj4'),
    ('peds',            'peds',      '1N5LVYAg9FyTn5igAwrqtU_OzZ-J35ZzURXj4UR33j1w'),
    ('recovery',        'recovery',  '17YjhjgvT3PWx2YLsdFhoo8kuutXYIDaReXgIblFPgWE'),
    ('ideal-client',    'ideal',     '1THlM3K1NE1bRsWzxZyyxbQ3RjT64aDQKvFN3nCGucdQ'),
    ('bloodwork',       'bloodwork', '1-XUrcpbWtKoNsi8_WksWJrdU2CdLHTDfS40ztMxbKl4'),
    ('training',        'training',  '1XOmLeLoFm753bmQsIA8T-cmZ2tJoQjI7tu7lvsqqvaU'),
    ('sourcing',        'sourcing',  '1EhtuFsmY--j_DvbzveMDDyDcRuCK_fvyXVR3HuavOZo'),
]
LOGO_MD5 = '5a74dda7167fac49ee68202e0077874e'   # the TRT-GUY wordmark at the top of every doc
TOC_HEADS = {'table of contents', 'table of contents:', 'index', 'contents'}


def fetch_zip(doc_id):
    r = subprocess.run(['curl', '-sfL', f'https://docs.google.com/document/d/{doc_id}/export?format=zip'],
                       capture_output=True)
    if r.returncode or not r.stdout.startswith(b'PK'):
        sys.exit(f'Could not export {doc_id}: is it shared as "anyone with the link"?')
    return zipfile.ZipFile(io.BytesIO(r.stdout))


def class_styles(soup):
    """Map each Google class (c12 ...) to bold / italic / underline / strike flags."""
    css = ''.join(s.get_text() for s in soup.find_all('style'))
    out = {}
    for sel, body in re.findall(r'\.(c\d+)\{([^}]*)\}', css):
        f = out.setdefault(sel, set())
        if re.search(r'font-weight:\s*(700|bold)', body): f.add('b')
        if 'font-style:italic' in body: f.add('i')
        if 'text-decoration:underline' in body: f.add('u')
        if 'line-through' in body: f.add('s')
    return out


def real_href(h):
    if h.startswith('https://www.google.com/url?'):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(h).query).get('q', [''])[0]
        return q or h
    return h


def slugify(t):
    return re.sub(r'[^a-z0-9]+', '-', t.lower()).strip('-')[:60] or 'section'


class Builder:
    def __init__(self, slug, zf):
        self.slug, self.zf = slug, zf
        name = next(n for n in zf.namelist() if n.endswith('.html'))
        self.soup = BeautifulSoup(zf.read(name).decode('utf-8'), 'html.parser')
        self.styles = class_styles(self.soup)
        self.imgdir = os.path.join(OUT, slug, 'img')
        self.images = {}
        self.title = ''
        self.toc = []          # (id, text)
        self.ids = set()

    # ---------- inline ----------
    def flags(self, el):
        f = set()
        for c in el.get('class', []) or []:
            f |= self.styles.get(c, set())
        return f

    def image(self, img):
        src = img.get('src', '')
        if src not in self.zf.namelist():
            return ''
        data = self.zf.read(src)
        if len(data) < 2000 or hashlib.md5(data).hexdigest() == LOGO_MD5:
            return ''          # spacer pixels and the logo banner
        if src not in self.images:
            os.makedirs(self.imgdir, exist_ok=True)
            fn = f'{len(self.images)+1}{os.path.splitext(src)[1].lower() or ".png"}'
            path = os.path.join(self.imgdir, fn)
            with open(path, 'wb') as fh:
                fh.write(data)
            # keep pages light: cap the long side at 1200px (macOS sips)
            subprocess.run(['sips', '-Z', '1200', path], capture_output=True)
            self.images[src] = fn
        alt = html.escape(img.get('alt', '') or '', quote=True)
        return f'<img src="img/{self.images[src]}" alt="{alt}" loading="lazy">'

    def inline(self, node):
        if isinstance(node, NavigableString):
            return html.escape(str(node).replace('\xa0', ' '), quote=False)
        if not isinstance(node, Tag):
            return ''
        if node.name == 'img':
            return self.image(node)
        if node.name == 'br':
            return '<br>'
        inner = ''.join(self.inline(c) for c in node.children)
        if node.name == 'a' and node.get('href'):
            h = real_href(node['href'])
            if h.startswith('#'):
                return inner       # links into the doc's own table of contents
            return f'<a href="{html.escape(h, quote=True)}" target="_blank" rel="noopener">{inner}</a>'
        if node.name == 'span':
            f = self.flags(node)
            if not inner.strip():
                return inner
            if 's' in f: inner = f'<s>{inner}</s>'
            if 'i' in f: inner = f'<em>{inner}</em>'
            if 'b' in f: inner = f'<strong>{inner}</strong>'
        return inner

    # ---------- blocks ----------
    def heading(self, el, level):
        text = el.get_text(' ', strip=True).replace('\xa0', ' ')
        if not text:
            return ''
        hid = slugify(text)
        while hid in self.ids:
            hid += '-x'
        self.ids.add(hid)
        if level == 2:
            self.toc.append((hid, text))
        inner = ''.join(self.inline(c) for c in el.children)
        inner = re.sub(r'</?strong>', '', inner)   # headings are bold already
        return f'<h{level} id="{hid}">{inner}</h{level}>'

    def list_level(self, el):
        for c in el.get('class', []):
            m = re.match(r'lst-kix_.*-(\d+)$', c)
            if m:
                return int(m.group(1))
        return 0

    def build(self):
        body = self.soup.body
        out, skip_toc = [], False
        kids = [k for k in body.children if isinstance(k, Tag)]
        for el in kids:
            text = el.get_text(' ', strip=True).replace('\xa0', ' ')
            cls = el.get('class', []) or []
            if el.name == 'p' and ('title' in cls or 'subtitle' in cls):
                if text and not self.title:
                    self.title = text
                    continue
                if text:                       # a later "Title"-styled line is really a section heading
                    out.append(self.heading(el, 2))
                continue
            if el.name in ('h1', 'h2', 'h3', 'h4', 'p') and text.lower().rstrip(':') in {t.rstrip(':') for t in TOC_HEADS}:
                skip_toc = True
                continue
            if skip_toc:
                if el.name in ('ul', 'ol') or not text:
                    continue
                skip_toc = False
            if el.name == 'hr' or el.name == 'div':
                continue
            if el.name in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
                lvl = min(int(el.name[1]) + 1, 5)
                h = self.heading(el, lvl)
                if h: out.append(h)
                continue
            if el.name == 'p':
                inner = ''.join(self.inline(c) for c in el.children).strip()
                if not re.sub(r'<br>|\s', '', inner):
                    continue
                if inner.startswith('<img') and inner.count('<img') == 1 and not re.sub(r'<img[^>]*>', '', inner).strip():
                    out.append(f'<figure>{inner}</figure>')
                else:
                    out.append(f'<p>{inner}</p>')
                continue
            if el.name in ('ul', 'ol'):
                lvl = self.list_level(el)
                items = []
                for li in el.find_all('li', recursive=False):
                    inner = ''.join(self.inline(c) for c in li.children).strip()
                    if re.sub(r'<br>|\s', '', inner):
                        items.append(f'<li>{inner}</li>')
                if not items:
                    continue
                attrs = f' class="lvl{lvl}"' if lvl else ''
                if el.name == 'ol':
                    st = el.get('start')
                    if st and st != '1': attrs += f' start="{st}"'
                    if lvl % 3 == 1: attrs += ' type="a"'
                    elif lvl % 3 == 2: attrs += ' type="i"'
                out.append(f'<{el.name}{attrs}>' + ''.join(items) + f'</{el.name}>')
                continue
            if el.name == 'table':
                rows = []
                for tr in el.find_all('tr'):
                    cells = ''.join('<td>' + ''.join(self.inline(c) for c in td.children) + '</td>' for td in tr.find_all('td'))
                    rows.append(f'<tr>{cells}</tr>')
                out.append('<div class="tbl"><table>' + ''.join(rows) + '</table></div>')
        # Google splits one numbered list into many <ol> when an image sits between items: join them back.
        joined = '\n'.join(out)
        joined = re.sub(r'</ul>\n<ul>', '', joined)
        return joined


PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'guide-template.html')).read()


def render(i, slug, item_id, title, toc, content, titles):
    lab = lambda g: html.escape(titles.get(g[0]) or g[0].replace("-", " ").title())
    prev_ = GUIDES[i-1] if i > 0 else None
    next_ = GUIDES[i+1] if i + 1 < len(GUIDES) else None
    toc_html = ''.join(f'<li><a href="#{h}">{html.escape(t)}</a></li>' for h, t in toc)
    nav = ''
    if prev_:
        nav += f'<a class="pn prev" href="../{prev_[0]}/"><span>← Previous</span><b>{lab(prev_)}</b></a>'
    else:
        nav += '<a class="pn prev" href="../"><span>← Back to</span><b>Checklist</b></a>'
    if next_:
        nav += f'<a class="pn next" href="../{next_[0]}/"><span>Next →</span><b>{lab(next_)}</b></a>'
    else:
        nav += '<a class="pn next" href="../"><span>Done →</span><b>Checklist</b></a>'
    return (PAGE.replace('{{TITLE}}', html.escape(title))
                .replace('{{ITEM_ID}}', item_id)
                .replace('{{STEP}}', str(i + 2))
                .replace('{{TOTAL}}', str(len(GUIDES) + 1))
                .replace('{{TOC}}', toc_html)
                .replace('{{TOC_CLASS}}', '' if len(toc) > 1 else ' notoc')
                .replace('{{CONTENT}}', content)
                .replace('{{NAV}}', nav))


def main():
    only = set(sys.argv[1:])
    titles = {}
    built = []
    for i, (slug, item_id, doc_id) in enumerate(GUIDES):
        if only and slug not in only:
            continue
        zf = fetch_zip(doc_id)
        d = os.path.join(OUT, slug)
        if os.path.isdir(os.path.join(d, 'img')):
            shutil.rmtree(os.path.join(d, 'img'))
        os.makedirs(d, exist_ok=True)
        b = Builder(slug, zf)
        content = b.build()
        title = b.title or slug.replace('-', ' ').title()
        titles[slug] = title
        built.append((i, slug, item_id, title, b.toc, content))
        print(f'{slug:14} {title!r:40} {len(b.toc)} sections, {len(b.images)} images')
    # previous/next labels use each guide's real title (cached so a single-guide rebuild still has them)
    cache = os.path.join(OUT, '.titles.json')
    import json
    try: known = json.load(open(cache))
    except Exception: known = {}
    known.update(titles)
    json.dump(known, open(cache, 'w'), indent=1)
    for i, slug, item_id, title, toc, content in built:
        page = render(i, slug, item_id, title, toc, content, known)
        with open(os.path.join(OUT, slug, 'index.html'), 'w') as fh:
            fh.write(page)


if __name__ == '__main__':
    main()
