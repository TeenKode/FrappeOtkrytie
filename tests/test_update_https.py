"""Only the recorded frontend on host loopback, with validated TLS."""
import contextlib
import io
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update_health as h


class HttpsTests(unittest.TestCase):
    def test_only_strict_specific_same_site_redirect_is_offered(self):
        import http.client
        site="fixture.localhost"
        for location,ok in (("https://fixture.localhost/api/method/ping",True),
                            ("https://fixture.localhost:444/api/method/ping",True),
                            ("https://elsewhere.test/api/method/ping",False),
                            ("https://a@fixture.localhost/api/method/ping",False),
                            ("https://fixture.localhost/api/method/ping?secret",False),
                            ("https://fixture.localhost/login",False),("/desk",False)):
            with self.subTest(location=location):
                conn=Mock(); resp=conn.getresponse.return_value;resp.status=308;resp.getheader.return_value=location
                output=io.StringIO()
                with patch.object(sys,"argv",["-c",site,"live"]),patch("time.sleep"),patch.object(http.client,"HTTPConnection",return_value=conn),contextlib.redirect_stdout(output):
                    if ok: exec(h.FRONTEND_CHECK,{})
                    else:
                        with self.assertRaisesRegex(RuntimeError,'REDIRECT_REJECTED'): exec(h.FRONTEND_CHECK,{})
                self.assertNotIn(site,output.getvalue())
                self.assertEqual(output.getvalue().strip(),("HTTPS 444" if ":444" in location else "HTTPS 443") if ok else "")

    def test_host_probe_binds_only_frontend_published_loopback(self):
        s=Mock(site="fixture.localhost");s.dc.return_value="HTTPS 443"
        for host,port,ok in (("0.0.0.0","443",True),("127.0.0.1","443",True),("192.0.2.55","443",False),("127.0.0.1","444",False)):
            row={"NetworkSettings":{"Ports":{"8443/tcp":[{"HostIp":host,"HostPort":port}]}}}
            with self.subTest(host=host,port=port),patch.object(h,"tls_request",return_value=(200,b'{"message":"pong"}')) as tls:
                if ok:
                    route=h.health(s,row,"live",None)
                    self.assertEqual(route,{"mode":"https-loopback","port":443})
                    args=tls.call_args.args
                    self.assertEqual(args[:2],("fixture.localhost",443))
                    self.assertTrue(args[2].check_hostname);self.assertEqual(args[2].verify_mode,ssl.CERT_REQUIRED)
                else:
                    with self.assertRaisesRegex(ValueError,"not uniquely published"): h.health(s,row,"live",None)
                    tls.assert_not_called()

    def test_tls_maintenance_live_cert_and_ca_drift_refuse(self):
        s=Mock(site="fixture.localhost");row={"NetworkSettings":{"Ports":{"8443/tcp":[{"HostIp":"127.0.0.1","HostPort":"443"}]}}}
        r={"mode":"https-loopback","port":443}; sha=Mock(return_value="wrong")
        with patch("time.sleep"):
            for phase,answer,ok in (("maintenance",(503,b"secret"),True),("live",(503,b"secret"),False),
                     ("live",(200,b'{"message":"pong"}'),True),("live",(200,b"PRIVATE"),False),
                     ("live",(308,b"location"),False)):
                with self.subTest(phase=phase,answer=answer),patch.object(h,"tls_request",return_value=answer):
                    if ok:self.assertEqual(h.health(s,row,phase,sha,route=r),r)
                    else:
                        with self.assertRaises(h.SafeHealthError) as err:h.health(s,row,phase,sha,route=r)
                        self.assertNotIn("PRIVATE",str(err.exception))
            with patch.object(h,"tls_request",side_effect=ssl.SSLCertVerificationError("hidden peer cert")) as tls:
                with self.assertRaisesRegex(h.SafeHealthError,"not trusted"):h.health(s,row,"live",sha,route=r)
                self.assertEqual(tls.call_count,1)
            with patch.object(h,"tls_request") as tls, patch.object(h,"ca_blob",return_value=b"changed"), self.assertRaisesRegex(ValueError,"CA changed"):
                h.health(s,row,"live",sha,route=dict(r,ca="/trusted/ca.crt",ca_sha="expected"))
            s.dc.assert_not_called();tls.assert_not_called()

    def test_https_dials_only_loopback_and_uses_site_for_sni_and_host(self):
        site="school.fixture"; context=Mock(); conn=Mock(); response=conn.getresponse.return_value
        response.status=200;response.read.return_value=b'{"message":"pong"}'
        from unittest.mock import MagicMock
        plain=MagicMock()
        with patch.object(h.socket,"create_connection",return_value=plain) as dial,patch.object(h.http.client,"HTTPSConnection",return_value=conn):
            self.assertEqual(h.tls_request(site,444,context),(200,b'{"message":"pong"}'))
        dial.assert_called_once_with(("127.0.0.1",444),timeout=2)
        context.wrap_socket.assert_called_once_with(plain.__enter__.return_value,server_hostname=site)
        conn.request.assert_called_once_with("GET",h.PING,headers={"Host":"school.fixture:444"})
