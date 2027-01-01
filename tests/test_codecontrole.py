"""Codecontrole 2/1/2027: codes van collega's afleiden via het portaal, foto na verwijderen, tekst van een tablet in de kaart."""
import os
import re
from datetime import timedelta
from pathlib import Path

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.util import dt as dt_util

from custom_components.btechnics_toegang.const import DOMAIN
from custom_components.btechnics_toegang.portaal import foto_pad

API = "/api/btechnics_toegang"


async def _opzetten(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    reg = hass.data[DOMAIN]["register"]
    d = reg.deur_toevoegen("Magazijn")
    return reg, d


async def test_ook_gelukte_codewijzigingen_zijn_begrensd(hass, hass_client_no_auth):
    reg, d = await _opzetten(hass)
    reg.toevoegen("t", naam="Collega", pin="583920", deuren=[d["id"]])
    p = reg.toevoegen("t", naam="Nieuwsgierig", pin="740163", deuren=[d["id"]])
    token = reg.portaal_token("t", p["id"])
    client = await hass_client_no_auth()
    huidig, gelukt = "740163", 0
    for i in range(30):   # 30 verschillende, geldige codes: elk antwoord zegt of een collega zo begint
        nieuw = f"{2071 + 13 * i}"
        r = await client.post(f"{API}/portaal/{token}/wijzig", json={"huidige_pin": huidig, "pin": nieuw, "pin2": nieuw})
        if r.status == 200:
            huidig, gelukt = nieuw, gelukt + 1
    assert 0 < gelukt <= 10, gelukt
    assert any("nieuwe code in 24 uur" in n["message"] for n in hass.data["persistent_notification"].values())
    # de eigen code opnieuw bewaren en gewone gegevens wijzigen blijft werken
    r = await client.post(f"{API}/portaal/{token}/wijzig", json={"huidige_pin": huidig, "pin": huidig, "pin2": huidig, "telefoon": "1"})
    assert r.status == 200
    # na een dag weer normaal
    reg.data["personen"][p["id"]]["pin_wissels"] = [t - 86401 for t in reg.data["personen"][p["id"]]["pin_wissels"]]
    r = await client.post(f"{API}/portaal/{token}/wijzig", json={"huidige_pin": huidig, "pin": "740163", "pin2": "740163"})
    assert r.status == 200


async def test_foto_weg_bij_definitief_verwijderen(hass, hass_ws_client):
    reg, d = await _opzetten(hass)
    ws = await hass_ws_client(hass)
    for i, actie in enumerate(("remove", "forget")):
        p = reg.toevoegen("t", naam=f"Weg {i}", deuren=[d["id"]])
        pad = Path(foto_pad(hass, p["id"]))
        pad.parent.mkdir(parents=True, exist_ok=True)
        pad.write_bytes(b"jpg")
        if actie == "forget":
            reg.uit_dienst("t", p["id"])
        await ws.send_json({"id": i + 1, "type": f"{DOMAIN}/manage/action", "action": actie, "entry": p["id"]})
        assert (await ws.receive_json())["success"]
        assert not pad.exists(), actie
    # wezen van vroeger gaan weg bij het opruimen, de foto van wie er nog is blijft
    blijft = reg.toevoegen("t", naam="Blijft", deuren=[d["id"]])
    goed, wees = Path(foto_pad(hass, blijft["id"])), Path(foto_pad(hass, "p_bestaatniet"))
    goed.write_bytes(b"jpg")
    wees.write_bytes(b"jpg")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=12, minutes=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert goed.exists() and not wees.exists()


async def test_status_van_een_tablet_is_geen_html(hass):
    reg, _ = await _opzetten(hass)
    t = {"id": "t_x"}
    reg.tablet_status(t, {"log_wachtrij": ["<img src=x onerror=alert(1)>"], "versie": 7, "batterij": {"a": 1}, "app_versie": "1.64"})
    assert t["status"]["log_wachtrij"] is None and t["status"]["batterij"] is None
    assert t["status"]["versie"] == 7 and t["status"]["app_versie"] == "1.64"
    # elke tekst uit t.status in de kaart loopt door esc(), behalve wat eerst op getal nagekeken is
    js = (Path(os.path.dirname(__file__)).parent / "custom_components/btechnics_toegang/frontend/btechnics-toegang.js").read_text()
    los = set(re.findall(r"\$\{t\.status\.(\w+)\}", js))
    assert los <= {"gezichten", "personen"}, los
