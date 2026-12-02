import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from reelgrab import extractor as ex
from reelgrab.client import IGClient
from reelgrab.dash import best_pair, parse_mpd
from reelgrab.downloader import plan_for
from reelgrab.shortcode import InvalidReelUrl, parse_url, pk_to_shortcode, shortcode_to_pk

SC = "DAbc123XyZ_"
MPD = """<?xml version="1.0"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period>
 <AdaptationSet contentType="video" mimeType="video/mp4">
  <Representation id="v1" bandwidth="900000" width="720" height="1280" codecs="avc1"><BaseURL>https://scontent.cdninstagram.com/v720.mp4</BaseURL></Representation>
  <Representation id="v2" bandwidth="3000000" width="1080" height="1920" codecs="avc1"><BaseURL>https://scontent.cdninstagram.com/v1080.mp4</BaseURL></Representation>
 </AdaptationSet>
 <AdaptationSet contentType="audio" mimeType="audio/mp4">
  <Representation id="a1" bandwidth="64000"><BaseURL>https://scontent.cdninstagram.com/a64.mp4</BaseURL></Representation>
  <Representation id="a2" bandwidth="128000"><BaseURL>https://scontent.cdninstagram.com/a128.mp4</BaseURL></Representation>
 </AdaptationSet>
</Period></MPD>"""

V1_ITEM = {
    "code": SC,
    "user": {"username": "someone"},
    "caption": {"text": "hello"},
    "video_duration": 12.3,
    "has_audio": True,
    "video_versions": [
        {"url": "https://scontent.cdninstagram.com/p480.mp4", "width": 480, "height": 854},
        {"url": "https://scontent.cdninstagram.com/p720.mp4", "width": 720, "height": 1280},
    ],
    "video_dash_manifest": MPD,
    "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/t.jpg"}]},
}


class Resp(SimpleNamespace):
    pass


def resp(text="", status=200, url="https://www.instagram.com/"):
    return Resp(text=text, status_code=status, url=url, headers={})


class FakeClient(IGClient):
    """routes requests to canned responses so tests never touch the network."""

    def __init__(self, routes):
        super().__init__()
        self.routes = routes
        self.calls = []

    def bootstrap(self):
        self.lsd, self.csrf = "LSDTOKEN", "CSRF"

    def resolve_share(self, code):
        return f"https://www.instagram.com/reel/{SC}/"

    def _route(self, method, url):
        self.calls.append((method, url))
        for key, val in self.routes.items():
            if key in url:
                return val() if callable(val) else val
        return resp("{}", 404, url)

    def get(self, url, **kw):
        return self._route("GET", url)

    def post(self, url, **kw):
        self.calls.append(("POST-DATA", kw.get("data")))
        return self._route("POST", url)

    def polite_sleep(self, seconds=0):
        pass


# ---------- shortcode ----------

@pytest.mark.parametrize("url,code,share", [
    (f"https://www.instagram.com/reel/{SC}/", SC, False),
    (f"https://instagram.com/reels/{SC}/?igsh=abc", SC, False),
    (f"https://www.instagram.com/p/{SC}/", SC, False),
    (f"https://www.instagram.com/someuser/reel/{SC}/", SC, False),
    (f"instagram.com/tv/{SC}", SC, False),
    ("https://www.instagram.com/share/reel/BAxyz123/", "BAxyz123", True),
    (SC, SC, False),
])
def test_parse_url(url, code, share):
    assert parse_url(url) == (code, share)


@pytest.mark.parametrize("bad", ["https://youtube.com/watch?v=x", "https://www.instagram.com/someuser/", "hi there"])
def test_parse_url_rejects(bad):
    with pytest.raises(InvalidReelUrl):
        parse_url(bad)


def test_shortcode_roundtrip():
    for pk in (1, 63, 64, 3_141_592_653_589_793_238, 2_934_812_734_986_123_456):
        assert shortcode_to_pk(pk_to_shortcode(pk)) == pk


def test_known_shortcode():
    # pair from yt-dlp's test suite: instagram://media?id=482584233761418119 -> /p/aye83DjauH/
    assert shortcode_to_pk("aye83DjauH") == 482584233761418119
    assert pk_to_shortcode(482584233761418119) == "aye83DjauH"


def test_private_shortcode_is_trimmed():
    assert shortcode_to_pk(SC + "x" * 28) == shortcode_to_pk(SC)


# ---------- dash ----------

def test_mpd_best_pair():
    v, a = best_pair(parse_mpd(MPD))
    assert v.url.endswith("v1080.mp4") and (v.width, v.height) == (1080, 1920)
    assert a.url.endswith("a128.mp4")


# ---------- normalize + plan ----------

def test_normalize_v1_and_plan(monkeypatch):
    m = ex.normalize(V1_ITEM, SC, "test")
    assert m.username == "someone" and m.caption == "hello" and len(m.videos) == 1
    assert m.videos[0].best_variant().height == 1280

    monkeypatch.setattr("reelgrab.downloader.ffmpeg_path", lambda: "/usr/bin/ffmpeg")
    p = plan_for(m.videos[0], "best")
    assert p.mode == "dash" and p.height == 1920 and p.audio_url.endswith("a128.mp4")
    assert plan_for(m.videos[0], "progressive").mode == "progressive"

    monkeypatch.setattr("reelgrab.downloader.ffmpeg_path", lambda: None)
    assert plan_for(m.videos[0], "best").mode == "progressive"


def test_normalize_carousel_skips_images():
    node = {"code": SC, "user": {"username": "u"}, "carousel_media": [
        {"image_versions2": {"candidates": [{"url": "x"}]}},
        {"video_versions": [{"url": "https://a/1.mp4", "width": 1, "height": 1}]},
        {"video_versions": [{"url": "https://a/2.mp4", "width": 1, "height": 1}]},
    ]}
    assert len(ex.normalize(node, SC, "t").videos) == 2


def test_normalize_legacy_graphql_shape():
    node = {"shortcode": SC, "owner": {"username": "legacy"}, "video_url": "https://a/v.mp4",
            "dimensions": {"width": 640, "height": 1136},
            "edge_media_to_caption": {"edges": [{"node": {"text": "cap"}}]}}
    m = ex.normalize(node, SC, "t")
    assert m.username == "legacy" and m.caption == "cap" and m.videos[0].variants[0].height == 1136


# ---------- strategies end to end (mocked network) ----------

def polaris_ok():
    return resp(json.dumps({"data": {"xig_polaris_media": {"if_not_gated_logged_out": V1_ITEM}}}))


def test_extract_polaris_first():
    c = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}'), "/api/graphql": polaris_ok})
    m = ex.extract(f"https://www.instagram.com/reel/{SC}/", c)
    assert m.source == "polaris_graphql"
    data = next(d for kind, d in c.calls if kind == "POST-DATA")
    assert data["doc_id"] == ex.POLARIS_DOC_ID and data["lsd"] == "LSDTOKEN"
    assert json.loads(data["variables"]) == {"media_id": str(shortcode_to_pk(SC))}


def test_extract_falls_back_to_webinfo():
    body = {"data": {"xdt_api__v1__media__shortcode__web_info": {"items": [V1_ITEM]}}}
    c = FakeClient({
        "get_ruling_for_content": resp('{"status":"ok"}'),
        "/api/graphql": resp('{"data":{"xig_polaris_media":null}}'),
        "/graphql/query": resp("for (;;);" + json.dumps(body)),
    })
    assert ex.extract(SC, c).source == "webinfo_graphql"


def test_extract_falls_back_to_post_page_relay_json():
    blob = {"require": [["ScheduledServerJS", "handle", None, [{"__bbox": {"require": [
        ["RelayPrefetchedStreamCache", "next", [], ["key", {"__bbox": {"result": {"data": {
            "xig_polaris_media": {"if_not_gated_logged_out": V1_ITEM}}}}}]]]}}]]]}
    page = f'<html><script type="application/json" data-sjs>{json.dumps(blob)}</script></html>'
    c = FakeClient({
        "get_ruling_for_content": resp('{"status":"ok"}'),
        "/api/graphql": resp("{}", 500),
        "/graphql/query": resp("<html>blocked</html>", 200),
        f"/p/{SC}/embed": resp("", 404),
        f"/p/{SC}/": resp(page, url=f"https://www.instagram.com/p/{SC}/"),
    })
    m = ex.extract(SC, c)
    assert m.source == "post_page" and m.username == "someone"


def test_extract_falls_back_to_embed_escaped_video_url():
    ctx = json.dumps({"context": {"media": {"shortcode": SC, "video_url": "https://scontent.cdninstagram.com/e.mp4?a=1&b=2"}}})
    embed = '<script>window.__x = {"contextJSON":' + json.dumps(ctx) + "};</script>"
    c = FakeClient({
        "get_ruling_for_content": resp('{"status":"ok"}'),
        "/api/graphql": resp("{}", 429),
        "/graphql/query": resp("{}", 429),
        f"/p/{SC}/embed": resp(embed),
        f"/p/{SC}/": resp("", url="https://www.instagram.com/accounts/login/"),
    })
    m = ex.extract(SC, c)
    assert m.source == "embed_page"
    assert m.videos[0].variants[0].url == "https://scontent.cdninstagram.com/e.mp4?a=1&b=2"


def test_extract_all_fail_reports_ruling():
    c = FakeClient({
        "get_ruling_for_content": resp('{"status":"fail","title":"Restricted Video","description":"18+"}'),
    })
    with pytest.raises(ex.ExtractionError) as e:
        ex.extract(SC, c)
    msg = str(e.value)
    assert "Restricted Video" in msg and "polaris_graphql" in msg and "embed_page" in msg


def test_share_link_resolves():
    c = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}'), "/api/graphql": polaris_ok})
    assert ex.extract("https://www.instagram.com/share/reel/BAxyz123/", c).shortcode == SC


# ---------- ffmpeg mux ----------

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_mux(tmp_path):
    from reelgrab.downloader import mux
    v, a, out = tmp_path / "v.mp4", tmp_path / "a.mp4", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=108x192:rate=10",
                    "-t", "1", "-an", "-c:v", "libx264", str(v)], check=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "1", "-vn", "-c:a", "aac", str(a)], check=True)
    mux(str(v), str(a), str(out))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                            "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.split()
    assert sorted(probe) == ["audio", "video"]


# ---------- web api ----------

def test_web_info_and_guards(monkeypatch):
    from fastapi.testclient import TestClient
    from reelgrab import web

    fake = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}'), "/api/graphql": polaris_ok})
    monkeypatch.setattr(web, "_client", fake)
    api = TestClient(web.app)

    assert api.get("/").status_code == 200
    assert api.get("/healthz").json()["ok"] is True

    j = api.get("/api/info", params={"url": f"https://www.instagram.com/reel/{SC}/"}).json()
    assert j["username"] == "someone" and j["source"] == "polaris_graphql"
    assert j["plans"][0]["video_url"] is None  # don't leak cdn urls through info, download goes via server

    assert api.get("/api/info", params={"url": "https://example.com/x"}).status_code == 400
    assert api.get("/api/thumb", params={"u": "https://evil.example.com/a.jpg"}).status_code == 400


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_make_compatible_reencodes_vp9(tmp_path):
    from reelgrab.downloader import make_compatible, probe_codecs
    f = tmp_path / "vp9.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=108x192:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "1",
                    "-c:v", "libvpx-vp9", "-c:a", "aac", str(f)], check=True)
    assert probe_codecs(str(f))["video"] == "vp9"
    assert make_compatible(str(f)) is True
    assert probe_codecs(str(f)) == {"video": "h264", "audio": "aac"}
    assert make_compatible(str(f)) is False  # already fine, left alone


# ---------- photo posts ----------

PHOTO_NODE = {
    "__typename": "XIGPolarisImageMedia",
    "code": SC,
    "pk": "4043167516674236190",
    "media_type": 1,
    "product_type": "feed",
    "user": {"username": "someone"},
    "caption": {"text": "a photo"},
    "display_uri": "https://scontent.cdninstagram.com/v/small_640.jpg",
    "original_width": 1440,
    "original_height": 1800,
    "image_versions2": {"candidates": [
        {"url": "https://scontent.cdninstagram.com/v/c_720.jpg", "width": 720, "height": 900},
        {"url": "https://scontent.cdninstagram.com/v/c_1440.jpg", "width": 1440, "height": 1800},
        {"url": "https://scontent.cdninstagram.com/v/c_320.jpg", "width": 320, "height": 400},
    ]},
}
VIDEO_NODE_NO_URLS = {
    "__typename": "XIGPolarisVideoMedia", "code": SC, "media_type": 2, "product_type": "clips",
    "user": {"username": "someone"},
    "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/v/cover.jpg",
                                        "width": 1080, "height": 1920}]},
}


def test_normalize_photo_node_picks_largest_candidate():
    m = ex.normalize(PHOTO_NODE, SC, "t")
    assert m.videos == [] and len(m.images) == 1
    assert m.images[0].url.endswith("c_1440.jpg") and m.images[0].pixels == 1440 * 1800
    assert m.to_dict()["images"][0]["width"] == 1440


def test_photo_image_fallbacks():
    res = {"__typename": "GraphImage", "display_resources": [
        {"src": "https://a/s.jpg", "config_width": 100, "config_height": 100},
        {"src": "https://a/b.jpg", "config_width": 640, "config_height": 640}]}
    assert ex.normalize(res, SC, "t").images[0].url == "https://a/b.jpg"
    flat = {"is_video": False, "display_url": "https://a/d.jpg", "dimensions": {"width": 5, "height": 6}}
    img = ex.normalize(flat, SC, "t").images[0]
    assert (img.url, img.width, img.height) == ("https://a/d.jpg", 5, 6)


def test_normalize_carousel_with_video_and_photo():
    node = {"code": SC, "user": {"username": "u"}, "carousel_media": [
        {"media_type": 1, "image_versions2": {"candidates": [{"url": "https://a/p.jpg", "width": 2, "height": 2}]}},
        {"media_type": 2, "video_versions": [{"url": "https://a/1.mp4", "width": 1, "height": 1}]},
    ]}
    m = ex.normalize(node, SC, "t")
    assert len(m.videos) == 1 and len(m.images) == 1


def test_video_node_without_urls_is_not_a_photo():
    m = ex.normalize(VIDEO_NODE_NO_URLS, SC, "t")
    assert m.videos == [] and m.images == []


def test_extract_photo_post_succeeds():
    body = {"data": {"xig_polaris_media": {"if_not_gated_logged_out": PHOTO_NODE}}}
    c = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}'),
                    "/api/graphql": resp(json.dumps(body))})
    m = ex.extract(f"https://www.instagram.com/p/{SC}/", c)
    assert m.source == "polaris_graphql" and len(m.images) == 1 and not m.videos


def test_extract_video_without_urls_falls_through_to_next_strategy():
    bad = {"data": {"xig_polaris_media": {"if_not_gated_logged_out": VIDEO_NODE_NO_URLS}}}
    good = {"data": {"xdt_api__v1__media__shortcode__web_info": {"items": [V1_ITEM]}}}
    c = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}'),
                    "/api/graphql": resp(json.dumps(bad)),
                    "/graphql/query": resp(json.dumps(good))})
    m = ex.extract(f"https://www.instagram.com/reel/{SC}/", c)
    assert m.source == "webinfo_graphql" and m.videos and not m.images


def test_page_scrape_finds_photo_post():
    html = f'<script type="application/json">{json.dumps({"x": {"items": [PHOTO_NODE]}})}</script>'
    assert ex._scrape_html(html, SC)["code"] == SC


def test_extract_failure_first_line_is_readable():
    c = FakeClient({"get_ruling_for_content": resp('{"status":"ok"}')})
    with pytest.raises(ex.ExtractionError) as e:
        ex.extract(f"https://www.instagram.com/p/{SC}/", c)
    first = str(e.value).splitlines()[0]
    assert first == ("Instagram wouldn't give us this post "
                     "(it may be private, removed, or rate-limiting logged-out downloads).")
    assert "all strategies failed" in str(e.value)


def test_download_image_writes_part_then_final(monkeypatch, tmp_path):
    import reelgrab.downloader as d
    from reelgrab.models import ImageItem, Media

    def fake_fetch(client, url, dest, progress=None, headers=None):
        assert dest.endswith(".part.jpg")
        Path(dest).write_bytes(b"img")
    monkeypatch.setattr(d, "fetch", fake_fetch)
    monkeypatch.setattr(d, "make_compatible", lambda p: pytest.fail("must not touch images"))
    m = Media("ABC", "someone", images=[ImageItem("https://scontent.cdninstagram.com/v/x.JPG?a=1", 1, 1)])
    assert d.download(m, None, str(tmp_path)) == [str(tmp_path / "someone_ABC.jpg")]
    assert (tmp_path / "someone_ABC.jpg").read_bytes() == b"img" and not list(tmp_path.glob("*.part*"))


def test_download_mixed_post_numbers_items(monkeypatch, tmp_path):
    import reelgrab.downloader as d
    from reelgrab.models import ImageItem, Media, VideoItem, VideoVariant
    monkeypatch.setattr(d, "fetch", lambda client, url, dest, progress=None, headers=None: Path(dest).write_bytes(b"d"))
    monkeypatch.setattr(d, "make_compatible", lambda p: False)
    m = Media("ABC", "someone",
              videos=[VideoItem(variants=[VideoVariant("https://x/v.mp4", 1, 1)])],
              images=[ImageItem("https://x/i.png", 1, 1)])
    out = d.download(m, None, str(tmp_path), "progressive")
    assert [Path(p).name for p in out] == ["someone_ABC_1.mp4", "someone_ABC_2.png"]


# ---------- photo posts with a song ----------

MUSIC_PHOTO_NODE = {**PHOTO_NODE, "music_metadata": {"audio_type": "licensed_music", "music_info": {
    "music_asset_info": {"title": "Song", "display_artist": "Artist", "duration_in_ms": 140990,
                         "progressive_download_url": "https://scontent.xx.fbcdn.net/o1/song.m4a"},
    "music_consumption_info": {"audio_asset_start_time_in_ms": 22050, "overlap_duration_in_ms": 90000,
                               "should_mute_audio": False}}}}


def test_normalize_photo_keeps_its_song():
    m = ex.normalize(MUSIC_PHOTO_NODE, SC, "v1_api")
    assert m.music.url.endswith("song.m4a")
    assert (m.music.start, m.music.duration, m.music.title, m.music.artist) == (22.05, 90.0, "Song", "Artist")
    assert m.to_dict()["music"]["start"] == 22.05


def test_song_ignored_when_muted_or_not_a_single_photo():
    muted = json.loads(json.dumps(MUSIC_PHOTO_NODE))
    muted["music_metadata"]["music_info"]["music_consumption_info"]["should_mute_audio"] = True
    assert ex.normalize(muted, SC, "t").music is None
    carousel = {**MUSIC_PHOTO_NODE, "carousel_media": [PHOTO_NODE, PHOTO_NODE]}
    assert ex.normalize(carousel, SC, "t").music is None
    assert ex.normalize(PHOTO_NODE, SC, "t").music is None


def test_download_photo_with_song_makes_one_mp4(monkeypatch, tmp_path):
    import reelgrab.downloader as d
    from reelgrab.models import ImageItem, Media, Music
    fetched = []

    def fake_fetch(client, url, dest, progress=None, headers=None):
        fetched.append(url)
        Path(dest).write_bytes(b"x")

    def fake_build(photo, song, out, start, duration):
        assert (start, duration) == (22.05, 90.0) and out.endswith(".part.mp4")
        Path(out).write_bytes(b"mp4")
    monkeypatch.setattr(d, "fetch", fake_fetch)
    monkeypatch.setattr(d, "photo_with_music", fake_build)
    monkeypatch.setattr(d, "ffmpeg_path", lambda: "ffmpeg")
    m = Media("ABC", "someone", images=[ImageItem("https://x/i.jpg", 1, 1)],
              music=Music("https://x/s.m4a", 22.05, 90.0))
    assert d.download(m, None, str(tmp_path)) == [str(tmp_path / "someone_ABC.mp4")]
    assert fetched == ["https://x/i.jpg", "https://x/s.m4a"]
    assert [p.name for p in tmp_path.iterdir()] == ["someone_ABC.mp4"]


def test_download_photo_falls_back_when_song_fails(monkeypatch, tmp_path):
    import reelgrab.downloader as d
    from reelgrab.models import ImageItem, Media, Music

    def fake_fetch(client, url, dest, progress=None, headers=None):
        if url.endswith(".m4a"):
            raise RuntimeError("cdn returned http 403")
        Path(dest).write_bytes(b"img")
    monkeypatch.setattr(d, "fetch", fake_fetch)
    monkeypatch.setattr(d, "ffmpeg_path", lambda: "ffmpeg")
    m = Media("ABC", "someone", images=[ImageItem("https://x/i.jpg", 1, 1)], music=Music("https://x/s.m4a"))
    assert d.download(m, None, str(tmp_path)) == [str(tmp_path / "someone_ABC.jpg")]
    assert [p.name for p in tmp_path.iterdir()] == ["someone_ABC.jpg"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_photo_with_music_builds_phone_friendly_mp4(tmp_path):
    from reelgrab.downloader import photo_with_music, probe_codecs
    photo, song = tmp_path / "p.jpg", tmp_path / "s.m4a"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=107x191",
                    "-frames:v", "1", str(photo)], check=True)  # odd size: h264 needs it rounded to even
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "6", "-c:a", "aac", str(song)], check=True)

    def length(p):
        return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                     "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout)

    clip, tail = tmp_path / "clip.mp4", tmp_path / "tail.mp4"
    photo_with_music(str(photo), str(song), str(clip), start=2.0, duration=3.0)
    assert probe_codecs(str(clip)) == {"video": "h264", "audio": "aac"}
    assert abs(length(clip) - 3.0) < 0.2
    photo_with_music(str(photo), str(song), str(tail), start=4.0, duration=10.0)  # song ends first
    assert abs(length(tail) - 2.0) < 0.3
