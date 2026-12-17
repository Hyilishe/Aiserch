import urllib.parse
import requests
import yt_dlp
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

app = Flask(__name__)
USER_AGENT = "Mozilla/5.0 (iPad; CPU OS 12_5_8 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/12.1.2 Mobile/15E148 Safari/604.1"

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/search")
def search():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"results": []})
    try:
        api_url = "https://rutube.ru" + "/api/search/video/"
        params = {"query": query, "page": 1, "per_page": 15, "client": "wdp"}
        resp = requests.get(api_url, params=params, headers={"User-Agent": USER_AGENT}, timeout=10)
        if resp.status_code != 200:
            return jsonify({"error": f"Rutube ответил кодом {resp.status_code}"})
        data = resp.json()
        results = []
        for item in data.get("results", []):
            video_url = item.get("video_url")
            if not video_url:
                continue
            sec = item.get("duration") or 0
            dur_str = f"{sec // 60}:{sec % 60:02d}" if sec else ""
            results.append({
                "title": item.get("title", "Без названия"),
                "url": video_url,
                "thumbnail": item.get("thumbnail_url", ""),
                "duration": dur_str,
                "author": (item.get("author") or {}).get("name", ""),
            })
        return jsonify({"results": results})
    except Exception as e:
        return jsonify({"error": f"Ошибка поиска: {str(e)}"})

@app.route("/api/resolve")
def resolve():
    target_url = request.args.get("url", "").strip()
    if not target_url:
        return jsonify({"error": "Не указана ссылка"})
    ydl_opts = {
        "format": "best[vcodec^=avc1][acodec^=mp4a][height<=720][ext=mp4]/best[vcodec^=avc1][height<=720]/best[height<=720][ext=mp4]/best[height<=720]/best",
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "http_headers": {"User-Agent": USER_AGENT},
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
            if "entries" in info and info["entries"]:
                info = info["entries"][0]
            video_url = info.get("url")
            if not video_url:
                return jsonify({"error": "Не удалось получить ссылку на видео"})
            return jsonify({
                "title": info.get("title", "Без названия"),
                "url": video_url,
                "height": info.get("height", "?"),
            })
    except Exception as e:
        return jsonify({"error": f"Ошибка yt-dlp: {str(e)}"})

@app.route("/api/proxy")
def proxy():
    target_url = request.args.get("url", "").strip()
    if not target_url:
        return "Missing url", 400
    referer = "https://rutube.ru" if "rutube" in target_url else "https://vk.com"
    req_headers = {"User-Agent": USER_AGENT, "Referer": referer}
    if request.headers.get("Range"):
        req_headers["Range"] = request.headers.get("Range")
    try:
        upstream = requests.get(target_url, headers=req_headers, stream=True, timeout=15)
    except requests.RequestException as e:
        return f"Upstream error: {e}", 502

    ctype = upstream.headers.get("Content-Type", "application/octet-stream")
    if ".m3u8" in target_url or "mpegurl" in ctype.lower():
        lines = []
        for line in upstream.text.splitlines():
            s = line.strip()
            if not s:
                lines.append(line)
            elif s.startswith("#"):
                if 'URI="' in s:
                    parts = s.split('URI="')
                    tag = parts[0]
                    for p in parts[1:]:
                        u, rest = p.split('"', 1)
                        tag += 'URI="/api/proxy?url=' + urllib.parse.quote(urllib.parse.urljoin(target_url, u), safe="") + '"' + rest
                    lines.append(tag)
                else:
                    lines.append(line)
            else:
                lines.append("/api/proxy?url=" + urllib.parse.quote(urllib.parse.urljoin(target_url, s), safe=""))
        return Response("\n".join(lines), status=upstream.status_code, content_type="application/vnd.apple.mpegurl")

    resp_headers = {h: upstream.headers[h] for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges") if h in upstream.headers}
    resp_headers.setdefault("Accept-Ranges", "bytes")
    def generate():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()
    return Response(stream_with_context(generate()), status=upstream.status_code, headers=resp_headers)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
