import urllib.parse
import requests
import yt_dlp
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

app = Flask(__name__)

USER_AGENT = (
    "Mozilla/5.0 (iPad; CPU OS 12_5_8 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/12.1.2 Mobile/15E148 Safari/604.1"
)

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/search")
def search():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"results": []})

    try:
        api_url = "https://rutube.ru"
        params = {
            "query": query,
            "page": 1,
            "per_page": 15,
            "client": "wdp",
        }
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        resp = requests.get(api_url, params=params, headers=headers, timeout=10)
        data = resp.json()

        results = []
        for item in data.get("results", []):
            video_url = item.get("video_url")
            if not video_url:
                continue

            duration_sec = item.get("duration") or 0
            mins = duration_sec // 60
            secs = duration_sec % 60
            dur_str = f"{mins}:{secs:02d}" if duration_sec else ""

            results.append({
                "title": item.get("title", "Без названия"),
                "url": video_url,
                "thumbnail": item.get("thumbnail_url", ""),
                "duration": dur_str,
                "author": (item.get("author") or {}).get("name", ""),
            })

        return jsonify({"results": results})
    except Exception as e:
        return jsonify({"error": f"Ошибка поиска: {e}"}), 500

@app.route("/api/resolve")
def resolve():
    target_url = request.args.get("url", "").strip()
    if not target_url:
        return jsonify({"error": "Не указана ссылка на видео"}), 400

    ydl_opts = {
        "format": (
            "best[vcodec^=avc1][acodec^=mp4a][height<=720][ext=mp4]/"
            "best[vcodec^=avc1][height<=720]/"
            "best[height<=720][ext=mp4]/"
            "best[height<=720]/best"
        ),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "http_headers": {"User-Agent": USER_AGENT},
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
            if "entries" in info and info["entries"]:
                info = info["entries"][0]

            video_url = info.get("url")
            if not video_url:
                return jsonify({"error": "Не удалось получить прямую ссылку на поток"}), 404

            ext = info.get("ext", "mp4")
            is_hls = ".m3u8" in video_url or ext == "m3u8" or info.get("protocol") in ("m3u8", "m3u8_native")

            return jsonify({
                "title": info.get("title", "Без названия"),
                "url": video_url,
                "is_hls": is_hls,
                "height": info.get("height", "?"),
            })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/proxy")
def proxy():
    target_url = request.args.get("url", "").strip()
    if not target_url:
        return "Missing url parameter", 400

    referer = "https://vk.com"
    if "rutube" in target_url:
        referer = "https://rutube.ru"

    req_headers = {
        "User-Agent": USER_AGENT,
        "Referer": referer,
    }

    range_header = request.headers.get("Range")
    if range_header:
        req_headers["Range"] = range_header

    try:
        upstream = requests.get(target_url, headers=req_headers, stream=True, timeout=15)
    except requests.RequestException as e:
        return f"Upstream error: {e}", 502

    content_type = upstream.headers.get("Content-Type", "application/octet-stream")

    if ".m3u8" in target_url or "mpegurl" in content_type.lower():
        text = upstream.text
        rewritten_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                rewritten_lines.append(line)
                continue

            if stripped.startswith("#"):
                if 'URI="' in stripped:
                    parts = stripped.split('URI="')
                    new_tag = parts[0]
                    for part in parts[1:]:
                        uri_val, rest = part.split('"', 1)
                        abs_uri = urllib.parse.urljoin(target_url, uri_val)
                        proxied_uri = "/api/proxy?url=" + urllib.parse.quote(abs_uri, safe="")
                        new_tag += 'URI="' + proxied_uri + '"' + rest
                    rewritten_lines.append(new_tag)
                else:
                    rewritten_lines.append(line)
            else:
                abs_url = urllib.parse.urljoin(target_url, stripped)
                proxied_url = "/api/proxy?url=" + urllib.parse.quote(abs_url, safe="")
                rewritten_lines.append(proxied_url)

        body = "\n".join(rewritten_lines)
        return Response(
            body,
            status=upstream.status_code,
            content_type="application/vnd.apple.mpegurl",
        )

    resp_headers = {}
    for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
        if h in upstream.headers:
            resp_headers[h] = upstream.headers[h]

    if "Accept-Ranges" not in resp_headers:
        resp_headers["Accept-Ranges"] = "bytes"

    def generate():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return Response(
        stream_with_context(generate()),
        status=upstream.status_code,
        headers=resp_headers,
    )

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
