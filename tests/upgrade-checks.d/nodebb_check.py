#!/usr/bin/python3 -I
"""NodeBB checks through nginx on the loopback, run inside the node.

The admin password is read from /etc/keel/secrets/app_password and never
printed. Checks: the forum page, a Coraza probe, the login (csrf token of
/api/config, POST /login), a new topic (write), its read back, an image
upload, the uploaded file served, and the delete of the topic.
Each line: pass|fail, check, detail.
"""
import http.cookiejar, io, json, ssl, struct, sys, time, urllib.error, urllib.parse, urllib.request, zlib

BASE = "https://127.0.0.1"
CTX = ssl._create_unverified_context()
JAR = http.cookiejar.CookieJar()
OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(JAR), urllib.request.HTTPSHandler(context=CTX))


def r(status, check, detail):
    print(f"{status}\t{check}\t{detail}", flush=True)


def call(method, path, data=None, headers=None):
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
    req.add_header("User-Agent", "keel-upgrade-test/1")
    try:
        resp = OPENER.open(req, timeout=60)
        return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def png(width=64, height=64):
    rows = b"".join(b"\x00" + b"".join(bytes((x * 4 % 256, y * 4 % 256, 128)) for x in range(width)) for y in range(height))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def coraza_on():
    """overlays.coraza of the instance description of this node"""
    try:
        import yaml
        with open("/etc/keel/instance.yaml", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        return (data.get("overlays") or {}).get("coraza") == "enabled"
    except (OSError, ImportError, ValueError):
        return True


def main():
    secret = open("/etc/keel/secrets/app_password").read().strip()
    st, body = call("GET", "/")
    r("pass" if st == 200 else "fail", "forum-page", st)
    st, _ = call("GET", "/?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E")
    if coraza_on():
        r("pass" if st == 403 else "fail", "coraza-probe", st)
    else:
        # the simple mode of NodeBB has no Coraza (tests/commission.yaml):
        # the probe only shows that the forum answers
        r("pass" if st == 200 else "fail", "coraza-probe", f"{st}, Coraza is off on this node")
    st, body = call("GET", "/api/config")
    token = json.loads(body)["csrf_token"]
    st, body = call("POST", "/login", urllib.parse.urlencode({"username": "admin", "password": secret}).encode(),
                    {"x-csrf-token": token, "Content-Type": "application/x-www-form-urlencoded"})
    del secret
    st2, body = call("GET", "/api/config")
    cfg = json.loads(body)
    r("pass" if cfg.get("uid") == 1 else "fail", "login", f"POST /login {st}, uid {cfg.get('uid')}")
    token = cfg["csrf_token"]
    hdr = {"x-csrf-token": token, "Content-Type": "application/json"}
    title = f"Upgrade test {int(time.time())}"
    text = "Written by the upgrade test of keel. " * 20
    st, body = call("POST", "/api/v3/topics", json.dumps({"cid": 1, "title": title, "content": text}).encode(), hdr)
    tid = None
    try:
        tid = json.loads(body)["response"]["tid"]
    except Exception:
        pass
    r("pass" if st == 200 and tid else "fail", "topic-create", f"{st}, tid {tid}")
    st, body = call("GET", f"/api/topic/{tid}")
    ok = st == 200 and title in body.decode("utf-8", "replace")
    r("pass" if ok else "fail", "topic-read-back", f"{st}, title found: {ok}")
    data = png()
    boundary = "----keelut" + str(int(time.time()))
    form = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[]\"; filename=\"ut.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    st, body = call("POST", "/api/post/upload", form, {"x-csrf-token": token, "Content-Type": f"multipart/form-data; boundary={boundary}"})
    url = None
    try:
        j = json.loads(body)
        imgs = (j.get("response") or j).get("images") or j
        url = imgs[0]["url"] if isinstance(imgs, list) else None
    except Exception:
        pass
    r("pass" if st == 200 and url else "fail", "image-upload", f"{st}, {len(data)} bytes, url {'given' if url else 'none'}")
    if url:
        path = urllib.parse.urlparse(url).path
        st, got = call("GET", path)
        # NodeBB writes the image again (it strips the EXIF data by default),
        # so the bytes differ from the upload: the served file must be a PNG
        ok = st == 200 and got[:8] == data[:8] and len(got) > 0
        r("pass" if ok else "fail", "upload-served", f"{st}, a PNG of {len(got)} bytes")
    if tid:
        st, _ = call("DELETE", f"/api/v3/topics/{tid}", None, hdr)
        r("pass" if st == 200 else "fail", "topic-delete", st)


main()
