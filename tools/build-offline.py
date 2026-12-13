#!/usr/bin/env python3
"""
Build the standalone OFFLINE edition of the Epiphany Schools website & portal.

The result is a folder (and a .zip) that runs on one computer with no internet:
double-click index.html or portal.html. Photos and fonts are bundled, and all
school data is kept in that computer's browser (with backup / restore in the
portal). The online edition (Supabase database) is not affected.

Usage:   python3 tools/build-offline.py
Output:  dist/Epiphany-Schools-Offline/  and  dist/Epiphany-Schools-Offline.zip

Needs internet access while building (to fetch the photos from Unsplash and the
fonts from the npm registry); the finished package needs none.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = 'Epiphany-Schools-Offline'
DIST = os.path.join(ROOT, 'dist')
OUT = os.path.join(DIST, NAME)

PHOTO_WIDTH = 1600          # one size per photo, good enough for full-width banners
PHOTO_QUALITY = 72
FONTS = {                   # npm package -> weights used by the site
    '@fontsource/dm-sans': ['400', '500', '600', '700'],
    '@fontsource/playfair-display': ['600', '700', '800'],
}
FONT_VERSIONS = {'@fontsource/dm-sans': '5.0.18', '@fontsource/playfair-display': '5.0.24'}
SUBSETS = ('latin', 'latin-ext')   # latin-ext carries the naira sign (₦)


def log(msg):
    print('  ' + msg, flush=True)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def must_replace(text, old, new, path, count=1):
    found = text.count(old)
    if found != count:
        sys.exit('build-offline: expected %d occurrence(s) of %r in %s, found %d — '
                 'the source changed; update tools/build-offline.py' % (count, old[:60], path, found))
    return text.replace(old, new)


def fetch(url, dest):
    """Download with curl (it already trusts this machine's proxy / CA settings)."""
    subprocess.run(['curl', '-sSfL', '--retry', '3', '-o', dest, url], check=True)


# ---------------------------------------------------------------------------
def copy_site():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    for name in ('index.html', 'portal.html', 'manifest.webmanifest', 'sw.js'):
        shutil.copy2(os.path.join(ROOT, name), OUT)
    for sub in ('assets/css', 'assets/js', 'assets/img'):
        shutil.copytree(os.path.join(ROOT, sub), os.path.join(OUT, sub))
    # The database library and connection settings are not needed offline.
    log('copied website files')


def bundle_photos():
    photos = os.path.join(OUT, 'assets', 'photos')
    os.makedirs(photos)
    ids = set()
    for dirpath, _, files in os.walk(OUT):
        for fn in files:
            if fn.endswith(('.js', '.css', '.html')):
                ids.update(re.findall(r'photo-\d+-[0-9a-f]+', read(os.path.join(dirpath, fn))))
    for pid in sorted(ids):
        url = 'https://images.unsplash.com/%s?auto=format&fit=crop&fm=jpg&w=%d&q=%d' % (pid, PHOTO_WIDTH, PHOTO_QUALITY)
        fetch(url, os.path.join(photos, pid + '.jpg'))
    log('bundled %d photos' % len(ids))

    unsplash = re.compile(r'https://images\.unsplash\.com/(photo-\d+-[0-9a-f]+)\?[^\'")\s]*')
    # Stylesheets live in assets/css, so photos are one folder up.
    for fn in ('site.css', 'portal.css'):
        p = os.path.join(OUT, 'assets', 'css', fn)
        write(p, unsplash.sub(r'../photos/\1.jpg', read(p)))
    for fn in ('index.html', 'portal.html'):
        p = os.path.join(OUT, fn)
        write(p, unsplash.sub(r'assets/photos/\1.jpg', read(p)))
    # Photo helpers in the scripts build Unsplash links from an id.
    p = os.path.join(OUT, 'assets', 'js', 'data.js')
    write(p, must_replace(read(p),
                          "const IMG = id => 'https://images.unsplash.com/' + id + '?auto=format&fit=crop&w=1200&q=80';",
                          "const IMG = id => 'assets/photos/' + id + '.jpg';", p))
    p = os.path.join(OUT, 'assets', 'js', 'site.js')
    write(p, must_replace(read(p),
                          "const IMG = id => 'https://images.unsplash.com/' + id + '?auto=format&fit=crop&w=1800&q=80';",
                          "const IMG = id => 'assets/photos/' + id + '.jpg';", p))
    left = [fn for fn in os.listdir(os.path.join(OUT, 'assets', 'js')) if 'images.unsplash.com' in read(os.path.join(OUT, 'assets', 'js', fn))]
    if left:
        sys.exit('build-offline: online photo links remain in ' + ', '.join(left))


def bundle_fonts():
    fonts_dir = os.path.join(OUT, 'assets', 'fonts')
    os.makedirs(fonts_dir)
    css = ['/* Bundled web fonts (SIL Open Font License 1.1 — see the LICENSE files in this folder). */']
    with tempfile.TemporaryDirectory() as tmp:
        for pkg, weights in FONTS.items():
            spec = '%s@%s' % (pkg, FONT_VERSIONS[pkg])
            res = subprocess.run(['npm', 'pack', spec, '--silent', '--pack-destination', tmp], check=True, capture_output=True, text=True)
            tgz = os.path.join(tmp, res.stdout.strip().splitlines()[-1])
            pkg_dir = os.path.join(tmp, pkg.split('/')[-1])
            with tarfile.open(tgz) as tar:
                tar.extractall(pkg_dir, filter='data')
            base = os.path.join(pkg_dir, 'package')
            family = pkg.split('/')[-1]
            shutil.copy2(os.path.join(base, 'LICENSE'), os.path.join(fonts_dir, family + '-LICENSE.txt'))
            for w in weights:
                block_css = read(os.path.join(base, w + '.css'))
                for block in re.findall(r'@font-face\s*\{.*?\}', block_css, re.S):
                    m = re.search(r"url\(\./files/([\w.-]+?-(%s)-%s-normal\.woff2)\)" % ('|'.join(re.escape(s) for s in SUBSETS), w), block)
                    if not m:
                        continue
                    woff2 = m.group(1)
                    shutil.copy2(os.path.join(base, 'files', woff2), os.path.join(fonts_dir, woff2))
                    rng = re.search(r'unicode-range:\s*([^;]+);', block)
                    fam = re.search(r"font-family:\s*'([^']+)'", block).group(1)
                    css.append("@font-face{font-family:'%s';font-style:normal;font-weight:%s;font-display:swap;"
                               "src:url(./%s) format('woff2');%s}" % (fam, w, woff2, ('unicode-range:%s;' % rng.group(1)) if rng else ''))
    write(os.path.join(fonts_dir, 'fonts.css'), '\n'.join(css) + '\n')
    log('bundled %d font files' % (len(css) - 1))

    google = re.compile(r'<link rel="preconnect" href="https://fonts\.googleapis\.com">'
                        r'<link rel="preconnect" href="https://fonts\.gstatic\.com" crossorigin>\n'
                        r'<link href="https://fonts\.googleapis\.com/css2\?[^"]+" rel="stylesheet">')
    for fn in ('index.html', 'portal.html'):
        p = os.path.join(OUT, fn)
        text, n = google.subn('<link rel="stylesheet" href="assets/fonts/fonts.css">', read(p))
        if n != 1:
            sys.exit('build-offline: could not find the Google Fonts links in ' + fn)
        write(p, text)


def offline_settings():
    # Local storage instead of the online database.
    write(os.path.join(OUT, 'assets', 'js', 'config.js'),
          "/* Offline edition: no online database. School data is saved in this computer's browser. */\n"
          "window.EPS_CONFIG = { supabaseUrl: '', supabaseKey: '' };\n")
    for fn in ('index.html', 'portal.html'):
        p = os.path.join(OUT, fn)
        write(p, must_replace(read(p), '<script src="assets/vendor/supabase-2.45.4.min.js"></script>\n', '', p))
    p = os.path.join(OUT, 'sw.js')
    write(p, must_replace(read(p), " './assets/vendor/supabase-2.45.4.min.js',", '', p))
    write(p, re.sub(r"const CACHE = '([\w-]+)';", r"const CACHE = '\1-offline';", read(p)))

    # The Google map needs the internet: show it only when connected.
    p = os.path.join(OUT, 'assets', 'js', 'site.js')
    text = read(p)
    start = text.index("      '<iframe class=\"map\"")
    end = text.index("</iframe></section>';", start) + len("</iframe></section>';")
    original = text[start:end]
    iframe = original[len("      "):-len("</section>';")]  # "'<iframe ...></iframe>"
    replacement = ("      (navigator.onLine ? " + iframe + "' : '<p class=\"hint c\" style=\"margin-top:30px\">"
                   "The map is shown when this computer is connected to the internet.</p>') + '</section>';")
    write(p, text[:start] + replacement + text[end:])
    log('switched to on-this-computer storage')

    left = []
    for dirpath, _, files in os.walk(OUT):
        for fn in files:
            if fn.endswith(('.html', '.css')):
                t = read(os.path.join(dirpath, fn))
                left += [fn + ': ' + u for u in re.findall(r'https://(?:fonts|images)\.[\w.]+', t)]
    if left:
        sys.exit('build-offline: online resources remain: ' + '; '.join(left))


def add_instructions():
    write(os.path.join(OUT, 'START HERE.txt'), """EPIPHANY SCHOOLS - OFFLINE EDITION
==================================

This copy of the school website and portal works with NO internet.

HOW TO OPEN
1. Unzip this folder (right-click the .zip > Extract All). Do not run it from inside the zip.
2. Double-click  index.html   for the school website, or
                 portal.html  for the staff & parent portal.
   Use Google Chrome or Microsoft Edge.

SAMPLE LOGINS (portal)
   Administrator   admin    / admin123
   Teacher         teacher  / teacher123
   Parent          parent   / parent123
   Student         student  / student123

IMPORTANT - WHERE THE DATA IS KEPT
- Everything you type is saved inside this computer's web browser.
  It is NOT shared with other computers or with the online website.
- Use the same computer AND the same browser each time.
- Clearing the browser's history/"site data" deletes the records.
- Back up regularly: Portal > Data & backup > Download backup.
  To move to another computer, copy the backup file and use
  "Restore from backup" there.
- Passwords in this edition are only stored in the browser and are
  for demonstration. For real families, use the online edition:
  https://epiphany-schools.vercel.app

GOING LIVE ON THIS COMPUTER
Portal > Data & backup > Start fresh removes the sample pupils and staff.
Then fill in Settings, add staff and import students.

Needs no installation. Photos and fonts are included.
Fonts: DM Sans and Playfair Display (SIL Open Font License, see assets/fonts).
Sample photos: Unsplash (free to use under the Unsplash License).
""")


def make_zip():
    path = os.path.join(DIST, NAME + '.zip')
    if os.path.exists(path):
        os.remove(path)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for dirpath, _, files in os.walk(OUT):
            for fn in sorted(files):
                full = os.path.join(dirpath, fn)
                z.write(full, os.path.join(NAME, os.path.relpath(full, OUT)))
    log('wrote %s (%.1f MB)' % (os.path.relpath(path, ROOT), os.path.getsize(path) / 1e6))
    return path


if __name__ == '__main__':
    print('Building the offline edition…')
    copy_site()
    bundle_photos()
    bundle_fonts()
    offline_settings()
    add_instructions()
    make_zip()
    print('Done.')
