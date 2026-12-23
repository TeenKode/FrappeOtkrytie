"""Check the same isolated frontend route before downtime and after switching."""
import http.client
import json
import re
import hashlib
import os
import stat
from pathlib import Path
import socket
import ssl
import time

from app_release_guard import require

class SafeHealthError(ValueError):
    """Closed vocabulary only; may be safely recorded in the transaction."""


PING="/api/method/ping"
# Runs inside the existing backend. Only a closed token is emitted for success
# or a same-site HTTP→HTTPS redirect. Do not follow or echo arbitrary locations.
FRONTEND_CHECK = """
import http.client,json,socket,sys,time
from urllib.parse import urlsplit
reason="NETWORK"
for _ in range(30):
    c=http.client.HTTPConnection("frontend",8080,timeout=2)
    try:
        c.request("GET","/api/method/ping",headers={"Host":sys.argv[1]})
        r=c.getresponse(); reason=f"HTTP_{r.status}"
        if r.status in (301,308):
            try:
                u=urlsplit(r.getheader("Location") or "")
                ok=u.scheme=="https" and u.hostname==sys.argv[1].lower() and u.username is None and u.password is None and u.path=="/api/method/ping" and not u.query and not u.fragment
                port=u.port if u.port is not None else 443
                if ok and 1<=port<=65535: print("HTTPS "+str(port)); break
            except ValueError: pass
            raise RuntimeError("OTK_HTTP=REDIRECT_REJECTED")
        if r.status==503 and sys.argv[2]=="maintenance": print("OK"); break
        if r.status==200:
            reason="HTTP_200_NOT_PONG"
            try: value=json.loads(r.read(2048))
            except (ValueError,UnicodeError): value=None
            if isinstance(value,dict) and value.get("message")=="pong": print("OK"); break
    except socket.gaierror: reason="DNS"
    except ConnectionRefusedError: reason="CONNECTION_REFUSED"
    except TimeoutError: reason="TIMEOUT"
    except (OSError,http.client.HTTPException): reason="NETWORK"
    finally: c.close()
    time.sleep(1)
else: raise RuntimeError("OTK_HTTP="+reason)
"""


def check_published_port(row,port):
    require(isinstance(port,int) and 1<=port<=65535, "Invalid HTTPS health port")
    bindings=row["NetworkSettings"].get("Ports") or {}
    matched={dest for dest,refs in bindings.items() if dest.endswith("/tcp") and any(
        b["HostIp"] in ("0.0.0.0","127.0.0.1") and b["HostPort"]==str(port) for b in (refs or []))}
    require(len(matched)==1, "HTTPS redirect port is not uniquely published by this frontend on IPv4 loopback; no external probe")


def tls_request(site,port,context):
    # Connect only to the host's loopback socket. Use the actual site name for
    # TLS SNI/verification and HTTP routing. No proxy, DNS lookup or redirects.
    c=http.client.HTTPSConnection(site,port=port,context=context,timeout=2)
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=2) as plain:
            c.sock=context.wrap_socket(plain,server_hostname=site)
            host=site if port==443 else f"{site}:{port}"
            c.request("GET",PING,headers={"Host":host})
            r=c.getresponse()
            return r.status, r.read(2048) if r.status==200 else b""
    finally: c.close()


def ca_blob(path):
    p=Path(path); trusted={0,os.geteuid()}
    require(p.is_absolute() and p.resolve(strict=True)==p, "Health CA must be an absolute non-symlink path")
    for parent in p.parents:
        st=parent.stat()
        require(st.st_uid in trusted and (not st.st_mode & 0o022 or
                (parent==Path("/tmp") and st.st_uid==0 and st.st_mode & stat.S_ISVTX)),
                "Untrusted parent directory of health CA")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        st=os.fstat(stream.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid in trusted and not st.st_mode & 0o022
                and 0<st.st_size<=1024*1024,"Health CA must be a trusted regular PEM file")
        data=stream.read(1024*1024+1)
    require(0<len(data)<=1024*1024 and b"-----BEGIN CERTIFICATE-----" in data and b"PRIVATE KEY-----" not in data,
            "Supply only trusted public CA certificates, not private keys")
    return data


def check_tls(s,row,phase,route,sha):
    check_published_port(row,route["port"])
    context=ssl.create_default_context()
    if route.get("ca"):
        data=ca_blob(route["ca"])
        require(hashlib.sha256(data).hexdigest()==route["ca_sha"], "Named health CA changed; inspect it before recovery")
        try: context.load_verify_locations(cadata=data.decode("ascii"))
        except (ssl.SSLError,UnicodeError):
            raise SafeHealthError("Invalid public CA PEM; verify the trusted CA file") from None
    reason="network unavailable"
    for _ in range(30):
        try:
            status,body=tls_request(s.site,route["port"],context)
            reason=f"HTTP {status}"
            if status==503 and phase=="maintenance": return
            if status==200:
                try: value=json.loads(body)
                except (ValueError,UnicodeError): value=None
                if isinstance(value,dict) and value.get("message")=="pong": return
                reason="HTTP 200 without JSON pong"
        except ssl.SSLCertVerificationError as err:
            code=getattr(err,"verify_code",None)
            if code in (9,10): reason="certificate not yet valid or expired; verify dates and system clock"
            elif code in (62,64): reason="certificate SAN does not match the configured site"
            elif code in (24,79,92): reason="invalid CA certificate/CA key usage; fix the issuer or certificate chain"
            elif code in (2,18,19,20,21): reason="issuer not trusted or missing intermediate; fix the server chain or specify --health-ca /path/to/LocalCA.crt"
            else: reason="certificate not trusted; verify chain, issuer and site name"
            detail=f" (verify code {code})" if isinstance(code,int) and 0<=code<=999 else ""
            raise SafeHealthError("Frontend HTTPS: "+reason+detail) from None
        except (OSError,http.client.HTTPException):
            reason="TLS/network connection failed"
        time.sleep(1)
    raise SafeHealthError(f"Frontend HTTPS ({phase}): {reason}")


def health(s,row,phase,sha,*,route=None,ca=None):
    if route is not None and route["mode"]=="https-loopback":
        check_tls(s,row,phase,route,sha); return route
    answer=s.dc("exec","-T","backend","env/bin/python","-c",FRONTEND_CHECK,s.site,phase)
    if answer=="OK": return {"mode":"http-internal"}
    match=re.fullmatch(r"HTTPS ([1-9][0-9]{0,4})",answer)
    require(route is None and match,"Frontend health route changed or invalid; no external probe")
    port=int(match[1])
    selected={"mode":"https-loopback","port":port}
    if ca is not None:
        selected.update(ca=str(ca),ca_sha=hashlib.sha256(ca_blob(ca)).hexdigest())
    check_tls(s,row,phase,selected,sha)
    return selected
