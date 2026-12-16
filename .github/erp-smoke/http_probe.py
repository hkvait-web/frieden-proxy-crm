"""Exercise the actual Gunicorn HTTP listener inside a disposable container."""
import hashlib
import http.client
from http.cookies import SimpleCookie
import os
import re
import sys
from urllib.parse import urlencode


ATTACHMENT = b"Frieden Proxy pilot: dummy attachment only.\r\nSample record: TEST-001.\n"
FILENAME = "dummy-pilot-attachment.txt"
EXPECTED_SHA256 = hashlib.sha256(ATTACHMENT).hexdigest()
PORT = 8080
HOST = f"localhost:{PORT}"
SESSION_COOKIES = {}


def request(method, path, body=None, content_type=None):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    # Simulate the HTTPS proxy headers over the container's own loopback.
    headers = {"Host": HOST, "X-Forwarded-Proto": "https", "Referer": f"https://{HOST}/"}
    if SESSION_COOKIES:
        headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in SESSION_COOKIES.items())
    if content_type:
        headers["Content-Type"] = content_type
    try:
        conn.request(method, path, body=body, headers=headers)
        reply = conn.getresponse()
        payload = reply.read()
        for key, value in reply.getheaders():
            if key.lower() == "set-cookie":
                for name, cookie in SimpleCookie(value).items():
                    if cookie["max-age"] == "0":
                        SESSION_COOKIES.pop(name, None)
                    else:
                        SESSION_COOKIES[name] = cookie.coded_value
        return reply.status, payload, reply.getheader("Content-Disposition")
    finally:
        conn.close()


def csrf(page):
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', page)
    assert match, "The server did not render a CSRF token"
    return match[1]


def main():
    mode = sys.argv[1]
    if mode in {"503", "200"}:
        status, _, _ = request("GET", "/healthz")
        assert status == int(mode), f"Health expected {mode}; got {status}"
        print(f"PASS: real Gunicorn /healthz returned {status}")
        return

    status, page, _ = request("GET", "/login")
    assert status == 200
    status, _, _ = request("POST", "/login", urlencode({
        "email": os.environ["PILOT_OWNER_EMAIL"],
        "password": os.environ["PILOT_OWNER_PASSWORD"],
        "csrf_token": csrf(page).decode("ascii"),
    }), "application/x-www-form-urlencoded")
    assert status == 302, "The disposable owner could not sign in through Gunicorn"

    status, page, _ = request("GET", "/documents")
    assert status == 200, "The owner could not access the document library"
    if mode == "upload":
        token = csrf(page)
        multipart = (
            b'--pilot-smoke-boundary\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n'
            + token + b'\r\n--pilot-smoke-boundary\r\n'
            + b'Content-Disposition: form-data; name="file"; filename="dummy-pilot-attachment.txt"\r\n'
            + b'Content-Type: text/plain\r\n\r\n'
            + ATTACHMENT + b'\r\n--pilot-smoke-boundary--\r\n'
        )
        status, _, _ = request("POST", "/documents", multipart,
                               "multipart/form-data; boundary=pilot-smoke-boundary")
        assert status == 302, f"Document upload returned HTTP {status}"
        status, page, _ = request("GET", "/documents")
        assert status == 200

    links = re.findall(rb'href="(/documents/\d+/download)"', page)
    assert len(links) == 1 and FILENAME.encode("ascii") in page, "Expected one dummy document"
    status, data, disposition = request("GET", links[0].decode("ascii"))
    assert status == 200 and disposition and FILENAME in disposition
    assert data == ATTACHMENT, "Downloaded bytes differ from the original dummy attachment"
    assert hashlib.sha256(data).hexdigest() == EXPECTED_SHA256
    print(f"PASS: {mode} through Gunicorn; dummy attachment SHA-256 {EXPECTED_SHA256}")


if __name__ == "__main__":
    main()
