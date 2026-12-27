"""27/12/2026 (Aikido): een ander certificaat op een deurtoestel geeft een melding, en houdt nooit iets tegen."""
import ssl
from unittest.mock import patch

from custom_components.btechnics_toegang import certificaat
from custom_components.btechnics_toegang.certificaat import CertificaatWacht


def _wacht(hass):
    meldingen = []
    return CertificaatWacht(hass, ssl.create_default_context(), lambda sleutel, tekst: meldingen.append((sleutel, tekst))), meldingen


async def test_melding_enkel_bij_wijziging(hass, hass_storage):
    w, m = _wacht(hass)
    toestel = {"cert": "a" * 64}
    with patch.object(certificaat, "lees_vingerafdruk", lambda host, ctx, poort: toestel["cert"]):
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.1") == "nieuw"
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.1") == "gelijk" and not m
        # onthouden over een herstart heen
        w, m = _wacht(hass)
        toestel["cert"] = "b" * 64
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.1") == "gewijzigd"
        assert len(m) == 1 and "Voordeur" in m[0][1] and "blijft gewoon werken" in m[0][1]
        # een keer melden, niet elke zes uur
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.1") == "gelijk" and len(m) == 1
        # een ander adres in de instellingen is geen alarm
        toestel["cert"] = "c" * 64
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.9") == "nieuw" and len(m) == 1


async def test_onbereikbaar_toestel_breekt_niets(hass, hass_storage):
    w, m = _wacht(hass)
    with patch.object(certificaat, "lees_vingerafdruk", side_effect=OSError("weg")):
        assert await w.async_controleer("deur1", "Voordeur", "10.0.0.1") == "onbekend" and not m


def test_vingerafdruk_van_echt_certificaat(tmp_path, socket_enabled):
    """Tegen een echte TLS-server met een zelf gemaakt certificaat, zoals de toestellen."""
    import datetime as dt
    import hashlib
    import socket
    import threading
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "toestel")])
    nu = dt.datetime.now(dt.UTC)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
         .not_valid_before(nu).not_valid_after(nu + dt.timedelta(days=1)).sign(k, hashes.SHA256()))
    (tmp_path / "c.pem").write_bytes(c.public_bytes(serialization.Encoding.PEM) + k.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    srv = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.load_cert_chain(tmp_path / "c.pem")
    luister = socket.create_server(("127.0.0.1", 0))

    def _een():
        s, _ = luister.accept()
        try:
            srv.wrap_socket(s, server_side=True).close()
        except OSError:
            pass
    d = threading.Thread(target=_een)
    d.start()
    cl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cl.check_hostname, cl.verify_mode = False, ssl.CERT_NONE
    try:
        gelezen = certificaat.lees_vingerafdruk("127.0.0.1", cl, luister.getsockname()[1])
    finally:
        d.join(5)
        luister.close()
    assert gelezen == hashlib.sha256(c.public_bytes(serialization.Encoding.DER)).hexdigest()


async def test_akuvox_melding_en_deur_blijft_open_gaan(hass, aioclient_mock):
    """Van begin tot eind: het certificaat wijzigt, er staat een melding in HA en de deur opent nog altijd."""
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
    from custom_components.btechnics_toegang.const import DOMAIN
    from .test_akuvox import IP, NepAkuvox
    nep = NepAkuvox()
    for p in ("user/get", "doorlog/get", "schedule/get"):
        aioclient_mock.get(f"https://{IP}/api/{p}", side_effect=nep.get)
    aioclient_mock.post(f"https://{IP}/api/relay/trig", json={"retcode": 0, "message": "OK"})
    toestel = {"cert": "a" * 64}
    with patch.object(certificaat, "lees_vingerafdruk", lambda host, ctx, poort: toestel["cert"]):
        entry = MockConfigEntry(domain=DOMAIN, data={})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        deur = hass.data[DOMAIN]["register"].deur_toevoegen("Voordeur", wie="test")
        hass.config_entries.async_update_entry(entry, options={"akuvox_aan": True, "akuvox_ip": IP, "akuvox_gebruiker": "api",
                                                               "akuvox_wachtwoord": "geheim", "akuvox_deur": deur["id"]})
        await hass.async_block_till_done(wait_background_tasks=True)
        toestel["cert"] = "b" * 64
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=6, minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)
        from homeassistant.components import persistent_notification as pn
        meldingen = hass.data[pn.DOMAIN] if pn.DOMAIN in hass.data else pn._async_get_or_create_notifications(hass)
        assert "btechnics_toegang_cert_akuvox1" in meldingen
        await hass.services.async_call(DOMAIN, "deur_openen", {"deur": "Voordeur"}, blocking=True)
        assert any("relay/trig" in str(c[1]) for c in aioclient_mock.mock_calls)
