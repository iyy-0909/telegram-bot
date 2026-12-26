"""Read a single public share page and its advertised MP4. Never use account cookies."""
import ipaddress
import json
import re
from urllib.parse import urljoin

import aiohttp
from yarl import URL

MAX_VIDEO = 50 * 1024 * 1024
_PAGE_HOSTS = {"www.iesdouyin.com", "www.douyin.com", "m.douyin.com"}
_MEDIA_SUFFIXES = (".douyinvod.com", ".douyinvod.cn", ".zjcdn.com", ".bytecdn.cn")
_SHARE = re.compile(
    r"https://(?:v\.douyin\.com/[a-z0-9_-]{4,80}"
    r"|(?:www\.|m\.)?(?:iesdouyin|douyin)\.com/(?:share/)?video/\d{10,22})"
    r"/?(?=[?#\s，。！、,;；)）】]|$)", re.I,
)
_VIDEO_PATH = re.compile(r"/(?:share/)?video/(\d{10,22})/?")
_LINK = re.compile(
    r"(?:https?://|www\.|(?:v\.|m\.)?(?:iesdouyin|douyin)\.com/)"
    r"[^\s，。！？、,;；：)）】》”]+", re.I,
)
_SHARE_BOILERPLATE = re.compile(
    r"(?:复制(?:此|这条|该)?(?:链接|口令|内容)?[\s，,]*(?:打开|到)抖音(?:极速版)?"
    r"|打开抖音(?=(?:搜索)?[\s，,]*(?:看看【|直接观看)))"
    r"(?:搜索)?[\s，,]*(?:直接观看(?:完整)?视频[！!。]?)?"
    r"|看看【[^【】\n]{1,80}的作品】|复制(?:此|这条|该)(?:链接|口令)"
)
# Only drop dates paired with a Douyin copy code. Standalone dates may be part of the story.
_SHARE_CODE = re.compile(
    r"(?<!\S)(?:\d{1,2}/\d{1,2}\s+)?"
    r"(?:[a-zA-Z]{3}:/|[a-zA-Z]@[a-zA-Z]\.[a-zA-Z]{2}|[a-zA-Z]\.[a-zA-Z]{2}@[a-zA-Z])"
    r"(?:\s+\d{1,2}/\d{1,2})?(?=\s|$)"
)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                  "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Accept-Encoding": "identity",
}


class VideoUnavailable(ValueError):
    pass


class PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, *args, **kwargs):
        results = await super().resolve(*args, **kwargs)
        for row in results:
            ip = ipaddress.ip_address(row["host"])
            if not ip.is_global or ip.is_multicast:
                raise VideoUnavailable("视频地址不可用")
        return results


def share_url(text):
    links = _SHARE.findall(text)
    if len(links) != 1:
        raise VideoUnavailable("请粘贴一条抖音视频分享链接")
    url = URL(links[0])
    if url.host == "v.douyin.com":
        return str(url)
    return f"https://www.iesdouyin.com/share/video/{_VIDEO_PATH.fullmatch(url.path)[1]}/"


def clean_post_text(text: str) -> str:
    """Keep editorial text and topic words, never the links or share instructions."""
    text = _SHARE_BOILERPLATE.sub(" ", _LINK.sub(" ", text))
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", "", text)
    text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    text = re.sub(r" (?=[，。！？；：、])", "", text)
    return re.sub(r"，[，,]+", "，", text).strip(" ，,；;")


def clean_share_text(text: str) -> str:
    text = _SHARE_CODE.sub(" ", text)
    text = re.sub(r"^\s*\d{1,2}\.\d{1,2}\s+(?=复制打开抖音)", "", text)
    return clean_post_text(text)


def checked_url(value, *, media):
    url = URL(value, encoded=True)
    host = url.raw_host or ""
    if (url.scheme != "https" or url.port != 443 or url.user is not None
            or not re.fullmatch(r"[a-z0-9.-]+", host) or "\\" in value):
        raise VideoUnavailable("视频地址不受支持")
    if media:
        allowed = host.endswith(_MEDIA_SUFFIXES) or (
            host in {"aweme.snssdk.com", "www.iesdouyin.com", "www.douyin.com"}
            and url.raw_path in {"/aweme/v1/playwm/", "/aweme/v1/play/"}
        )
    else:
        allowed = (host == "v.douyin.com" and re.fullmatch(r"/[a-zA-Z0-9_-]{4,80}/?", url.raw_path)
                   or host in _PAGE_HOSTS and _VIDEO_PATH.fullmatch(url.raw_path))
    if not allowed:
        raise VideoUnavailable("分享链接未指向可读取的抖音视频")
    return url


def _first_text(*values):
    for value in values:
        if isinstance(value, str) and (text := clean_post_text(value)):
            return text
    return ""


def _post_metadata(item):
    share = item.get("share_info")
    if not isinstance(share, dict):
        share = {}
    title = _first_text(item.get("title"), item.get("item_title"),
                        item.get("preview_title"), share.get("share_title"))
    description = _first_text(item.get("desc"), item.get("caption"),
                              item.get("description"), share.get("share_desc"))
    return title[:1024], description[:8000]


def _playback_details(page, page_url):
    match = _VIDEO_PATH.fullmatch(page_url.path)
    marker = re.search(r"window\._ROUTER_DATA\s*=\s*", page)
    if match and marker:
        data, _ = json.JSONDecoder().raw_decode(page, marker.end())
        for block in data["loaderData"].values():
            info = block.get("videoInfoRes") if isinstance(block, dict) else None
            items = info.get("item_list") if isinstance(info, dict) else None
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or str(item.get("aweme_id")) != match[1]:
                    continue
                # Keep text and playback URL tied to the same item, never to a recommendation.
                for url in item["video"]["play_addr"]["url_list"]:
                    if isinstance(url, str) and url.startswith("https://"):
                        return url, *_post_metadata(item)
    raise VideoUnavailable("分享页没有可读取的视频，请确认作品公开或选择本地视频")


def playback_url(page, page_url):
    return _playback_details(page, page_url)[0]


async def _read(session, value, *, media):
    limit = MAX_VIDEO if media else 2 * 1024 * 1024
    for _ in range(5):
        url = checked_url(value, media=media)
        async with session.get(url, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308):
                value = urljoin(str(url), response.headers["Location"])
                continue
            if response.status != 200 or (media and response.content_type not in
                                          {"video/mp4", "application/octet-stream"}):
                raise VideoUnavailable("抖音暂未提供可读取的视频，请稍后重试或选择本地视频")
            if (response.content_length or 0) > limit:
                raise VideoUnavailable("视频超过 50 MB，请选择本地视频" if media else "分享页面过大")
            body = bytearray()
            async for block in response.content.iter_chunked(65536):
                if len(body) + len(block) > limit:
                    raise VideoUnavailable("文件过大，请选择本地视频")
                body.extend(block)
            if media and body[4:8] != b"ftyp":
                raise VideoUnavailable("未获取到 MP4 视频，请选择本地视频")
            return bytes(body), url
    raise VideoUnavailable("分享链接跳转过多，请重新复制链接")


async def fetch_video_with_metadata(text: str) -> tuple[bytes, str, str]:
    start = share_url(text)
    try:
        async with aiohttp.ClientSession(
            headers=_HEADERS, cookie_jar=aiohttp.DummyCookieJar(),
            connector=aiohttp.TCPConnector(resolver=PublicResolver()),
            auto_decompress=False, timeout=aiohttp.ClientTimeout(total=40, sock_connect=8),
        ) as session:
            page, final = await _read(session, start, media=False)
            media, title, description = _playback_details(page.decode("utf-8"), final)
            body, _ = await _read(session, media, media=True)
            return body, title, description
    except VideoUnavailable:
        raise
    except (aiohttp.ClientError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise VideoUnavailable("无法读取抖音分享页，请重新复制链接或选择本地视频") from exc


async def fetch_video(text):
    video, _, _ = await fetch_video_with_metadata(text)
    return video
