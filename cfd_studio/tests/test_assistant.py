"""KI-Assistent: Werkzeugschleife mit einem nachgebauten Sprachmodell-Server (OpenAI- bzw. Ollama-Format)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from cfd_studio.core import assistant as asst
from cfd_studio.core.assistant import AiConfig, Assistant, AssistantError


class FakeModel:
    """HTTP-Server, der vorgegebene Antworten der Reihe nach liefert und die Anfragen mitschreibt."""

    def __init__(self, replies: list[dict], kind: str = "openai"):
        self.replies, self.requests, self.kind = list(replies), [], kind
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body, dict(self.headers)))
                msg = outer.replies.pop(0) if outer.replies else {"content": "Ende."}
                if body.get("stream"):
                    return self._stream(msg)
                data = {"message": {"role": "assistant", **msg}} if outer.kind == "ollama" else \
                    {"choices": [{"message": {"role": "assistant", **msg}}]}
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _stream(self, msg):
                """Antwort in kleinen Stücken: Ollama als JSON-Zeilen, OpenAI als Server-Sent Events."""
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson" if outer.kind == "ollama"
                                 else "text/event-stream")
                self.end_headers()
                for line in stream_lines(msg, outer.kind, outer.piece):
                    self.wfile.write(line.encode() + b"\n")
                    self.wfile.flush()

            def log_message(self, *a):
                pass

        self.piece = 3                           # Zeichen je gestreamtem Stück
        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()


def stream_lines(msg: dict, kind: str, n: int = 3) -> list[str]:
    """Eine Modellantwort so zerlegen, wie Ollama bzw. ein OpenAI-kompatibler Dienst sie streamt."""
    text = msg.get("content") or ""
    pieces = [text[i:i + n] for i in range(0, len(text), n)]
    if kind == "ollama":
        out = [json.dumps({"message": {"role": "assistant", "thinking": "hm "}, "done": False})]
        out += [json.dumps({"message": {"role": "assistant", "content": p}, "done": False}) for p in pieces]
        if msg.get("tool_calls"):
            out.append(json.dumps({"message": {"role": "assistant", "content": "",
                                               "tool_calls": msg["tool_calls"]}, "done": False}))
        return out + [json.dumps({"message": {"role": "assistant", "content": ""}, "done": True})]
    out = [": keep-alive"]
    out += ["data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": p}}]}) for p in pieces]
    for i, c in enumerate(msg.get("tool_calls") or []):
        args = c["function"]["arguments"]
        first = {"index": i, "id": c.get("id"), "type": "function",
                 "function": {"name": c["function"]["name"], "arguments": ""}}
        if c.get("extra_content"):
            first["extra_content"] = c["extra_content"]
        out.append("data: " + json.dumps({"choices": [{"index": 0, "delta": {"tool_calls": [first]}}]}))
        for k in range(0, len(args), n):                 # Argumente in Teilen, wie bei OpenAI
            part = {"index": i, "function": {"arguments": args[k:k + n]}}
            out.append("data: " + json.dumps({"choices": [{"index": 0, "delta": {"tool_calls": [part]}}]}))
    out.append("data: " + json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
    return out + ["data: [DONE]"]


def call(name, args, i=0, ollama=False):
    fn = {"name": name, "arguments": args if ollama else json.dumps(args)}
    return {"content": "", "tool_calls": [{"function": fn} if ollama else {"id": f"c{i}", "type": "function",
                                                                         "function": fn}]}


@pytest.fixture(scope="module")
def step(tmp_path_factory):
    from cfd_studio.geometry.test_models import write_cht_test_assembly
    return write_cht_test_assembly(tmp_path_factory.mktemp("step") / "Rohr_in_Rohr.step")


def make(fake, tmp_path, kind="openai"):
    out = []
    a = Assistant(AiConfig(kind=kind, base_url=fake.url + ("/v1" if kind != "ollama" else ""), model="test"),
                  root=tmp_path / "projekte", on_output=out.append)
    return a, out


def tool_msgs(a):
    return [m for m in a.history if m["role"] == "tool"]


def test_long_step_needs_confirmation_and_full_chain(step, tmp_path):
    setup = {"solids": [{"name": "fest_alu", "material": "aluminium", "bodies": ["body1"]},
                        {"name": "fest_stahl", "material": "steel", "bodies": ["body2"]}],
             "fluid_aenderung": {"fluid2": {"name": "abgas", "kind": "gas", "kg_h_gesamt": 10, "t_inlet": 300},
                                 "fluid1": {"name": "wasser", "kind": "liquid", "l_min_gesamt": 5}},
             "zelle_mm": 3}
    fake = FakeModel([call("teile", {}, 0), call("neu", {"symmetrie": "none"}, 1),
                      call("setup", {"aenderung": setup}, 2), {"content": "Setup steht. Soll ich vernetzen?"}])
    try:
        a, out = make(fake, tmp_path)
        a.set_step(step)
        said = []
        assert a.send("Bitte rechne die Baugruppe.", said.append) == "confirm"
        assert "DECKEL_ABGAS_EIN ← Deckel" in tool_msgs(a)[0]["content"]       # teile lief ohne Rückfrage
        assert [c["name"] for c in a.pending] == ["neu"] and a.project_dir is None
        assert a.send.__self__ is a and "Baugruppe zerlegen" in a.describe_pending()
        assert a.resume(True, said.append) == "done"
        assert a.project_dir is not None and any(a.project_dir.glob("*.cfdcht"))
        assert " " not in str(a.project_dir)
        results = [m["content"] for m in tool_msgs(a)]
        assert "2 Strömungsräume" in results[1]
        assert "Übernommen." in results[2] and "Aluminium 6063: Innenrohr" in results[2]
        assert said[-1] == "Setup steht. Soll ich vernetzen?"
        assert any("ZERLEGT" in line for line in out)                       # Ausgabe ging an die Oberfläche
        # das Modell bekam Werkzeugliste, Systemprompt und die Ergebnisse
        path, body, _ = fake.requests[-1]
        assert path == "/v1/chat/completions" and {t["function"]["name"] for t in body["tools"]} >= {"netz", "festigkeit"}
        assert body["messages"][0]["role"] == "system" and "CFD Studio" in body["messages"][0]["content"]
        assert body["messages"][-1]["role"] == "tool"
    finally:
        fake.close()


def test_declined_long_step_is_not_run(step, tmp_path):
    fake = FakeModel([call("neu", {}), {"content": "Gut, dann nicht."}])
    try:
        a, _ = make(fake, tmp_path)
        a.set_step(step)
        assert a.send("Zerlegen", lambda t: None) == "confirm"
        assert a.resume(False, lambda t: None) == "done"
        assert a.project_dir is None and not (tmp_path / "projekte").exists()
        assert "abgelehnt" in tool_msgs(a)[0]["content"]
    finally:
        fake.close()


def test_errors_go_back_to_the_model(tmp_path):
    fake = FakeModel([{"content": "", "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "loesche_alles", "arguments": "{}"}},
        {"id": "b", "type": "function", "function": {"name": "teile", "arguments": "{kein json"}},
        {"id": "c", "type": "function", "function": {"name": "zeige", "arguments": "{}"}}]},
        {"content": "Bitte zuerst eine STEP-Datei wählen."}])
    try:
        a, _ = make(fake, tmp_path)
        said = []
        assert a.send("Los", said.append) == "done"
        res = [m["content"] for m in tool_msgs(a)]
        assert "Unbekanntes Werkzeug" in res[0] and "kein gültiges JSON" in res[1] and "zuerst „neu“" in res[2]
        assert said == ["Bitte zuerst eine STEP-Datei wählen."]
    finally:
        fake.close()


def test_ollama_native_api_sets_context_length(step, tmp_path):
    fake = FakeModel([call("teile", {}, ollama=True), {"content": "<think>hm</think>Vier Deckel gefunden."}],
                     kind="ollama")
    try:
        a, _ = make(fake, tmp_path, kind="ollama")
        a.config.num_ctx = 20000
        a.set_step(step)
        said = []
        assert a.send("Was ist in der Datei?", said.append) == "done"
        assert said == ["Vier Deckel gefunden."]
        path, body, _ = fake.requests[1]
        assert path == "/api/chat" and body["options"]["num_ctx"] == 20000 and body["stream"] is False
        sent_call = [m for m in body["messages"] if m.get("tool_calls")][0]["tool_calls"][0]
        assert sent_call["function"]["arguments"] == {}                     # Objekt, kein JSON-Text
        assert body["messages"][-1]["role"] == "tool" and "Deckel" in body["messages"][-1]["content"]
    finally:
        fake.close()


def test_azure_header_and_api_version(tmp_path):
    fake = FakeModel([{"content": "OK"}])
    try:
        cfg = AiConfig(kind="azure", base_url=fake.url + "/openai/deployments/gpt", model="gpt",
                       api_key="geheim", api_version="2024-10-21")
        assert "OK" in asst.test_connection(cfg)
        path, _, headers = fake.requests[0]
        headers = {k.lower(): v for k, v in headers.items()}
        assert path == "/openai/deployments/gpt/chat/completions?api-version=2024-10-21"
        assert headers.get("api-key") == "geheim" and "authorization" not in headers
    finally:
        fake.close()


def test_no_server_gives_clear_message():
    with pytest.raises(AssistantError, match="Keine Verbindung"):
        asst.chat(AiConfig(base_url="http://127.0.0.1:9", timeout_s=3), [{"role": "user", "content": "x"}])


def test_busy_gui_blocks_long_steps(step, tmp_path):
    a = Assistant(AiConfig(), root=tmp_path, busy_check=lambda: "Die Oberfläche rechnet gerade.")
    a.set_step(step)
    with pytest.raises(AssistantError, match="rechnet gerade"):
        a.execute("neu", {})
    assert "Deckel" in a.execute("teile", {})                               # kurze Schritte gehen


def test_trim_keeps_head_and_tail():
    text = "Kopf\n" + "x\n" * 5000 + "@@0.5|Fortschritt\nENDE"
    t = asst._trim(text, 1000)
    assert t.startswith("Kopf") and t.endswith("ENDE") and "gekürzt" in t and "@@" not in t and len(t) < 1100


def test_settings_defaults_round_trip(tmp_path):
    from cfd_studio.app.config import AppSettings, load_settings, save_settings
    s = AppSettings(ai_kind="azure", ai_model="gpt-4.1", ai_api_key="k")
    save_settings(s, tmp_path / "s.json")
    cfg = AiConfig.from_settings(load_settings(tmp_path / "s.json"))
    assert (cfg.kind, cfg.model, cfg.api_key, cfg.num_ctx) == ("azure", "gpt-4.1", "k", 16384)
    assert AiConfig.from_settings(AppSettings(ai_temperature=-1)).temperature == -1
    assert AiConfig.from_settings(AppSettings()).base_url == "http://localhost:11434"


def test_old_skill_path_still_works(step):
    import subprocess
    import sys
    shim = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "cfd-simulation" / "scripts" / "sim.py"
    if not shim.is_file():
        pytest.skip("Skill-Ordner nicht vorhanden (Setup-Installation)")
    r = subprocess.run([sys.executable, str(shim), "teile", str(step)], capture_output=True, text=True,
                       encoding="utf-8", cwd="/")
    assert r.returncode == 0 and "6 Bauteilnamen" in r.stdout


def test_history_fits_small_ollama_context():
    """RX 580 mit 8192 Token Kontext: Verlauf wird so gekürzt, dass Ollama nichts abschneidet."""
    a = Assistant(AiConfig(kind="ollama", base_url="http://127.0.0.1:9", model="m", num_ctx=8192),
                  root=Path("/nonexistent"))
    assert a.history_limit() < 20000
    assert Assistant(AiConfig(kind="openai", base_url="x", model="m")).history_limit() == asst.HISTORY_CHARS
    for i in range(12):
        a.history.append({"role": "user", "content": f"Frage {i} " + "x" * 500})
        a.history.append({"role": "assistant", "content": "",
                          "tool_calls": [{"id": f"c{i}", "name": "zeige", "arguments": {}}]})
        a.history.append({"role": "tool", "tool_call_id": f"c{i}", "name": "zeige", "content": "y" * 6000})
    a.history.append({"role": "user", "content": "letzte Frage"})
    a._compact()
    assert sum(len(m.get("content") or "") for m in a.history) <= a.history_limit()
    assert a.history[0]["role"] == "system" and a.history[-1]["content"] == "letzte Frage"
    assert a.history[1]["role"] != "tool"


def test_setup_change_aliases_and_clear_errors():
    """Kleine Modelle erfinden Feldnamen: übliche werden übersetzt, der Rest klar abgelehnt (kein Traceback)."""
    from cfd_studio.core.sim_cli import check_setup_change
    cur = {"fluids": [{"key": "fluid1", "name": "wasser"}]}
    ok = check_setup_change({"festkörper": [{"name": "a", "werkstoff": "steel", "körper": ["body1"]}],
                             "fluid_aenderung": {"fluid1": {"eingang": "D1", "ausgang": "D2", "temperatur": 20}}}, cur)
    assert ok["solids"] == [{"name": "a", "material": "steel", "bodies": ["body1"]}]
    assert ok["fluid_aenderung"]["fluid1"] == {"inlet": "D1", "outlet": "D2", "t_inlet": 20}
    with pytest.raises(SystemExit) as e:
        check_setup_change({"netzfeinheit": "fein", "fluid_aenderung": {"fluid1": {"geschwindigkeit": 3}},
                            "solids": [{"name": "x", "bodies": []}]}, cur)
    msg = str(e.value)
    assert "Setup nicht übernommen" in msg and "netzfeinheit" in msg and "geschwindigkeit" in msg
    assert "es fehlt material" in msg and "Erlaubt je Fluid" in msg and "fluid1 (wasser)" in msg


def test_temperature_sent_and_example_saved(tmp_path):
    """Niedrige Temperatur geht an Ollama/OpenAI-kompatibel (nicht Azure); gelungene Gespräche landen als JSONL."""
    fake = FakeModel([{"content": "Hallo."}], kind="ollama")
    try:
        a, _ = make(fake, tmp_path, kind="ollama")
        assert a.config.temperature == 0.2
        a.send("Hi", lambda t: None)
        assert fake.requests[-1][1]["options"]["temperature"] == 0.2
        f = a.save_example()
        rec = json.loads(f.read_text(encoding="utf-8").splitlines()[-1])
        assert rec["messages"][0]["role"] == "system" and rec["messages"][-1]["content"] == "Hallo."
        assert {t["function"]["name"] for t in rec["tools"]} >= {"setup", "netz"}
        assert f.parent.parent == tmp_path / "projekte"
    finally:
        fake.close()
    for kind, sent in (("openai", True), ("azure", False)):
        fake = FakeModel([{"content": "ok"}])
        try:
            a, _ = make(fake, tmp_path, kind=kind)
            a.send("Hi", lambda t: None)
            assert ("temperature" in fake.requests[-1][1]) is sent, kind
        finally:
            fake.close()
    with pytest.raises(AssistantError):
        Assistant(AiConfig(), root=tmp_path).save_example()      # leeres Gespräch


def test_overload_is_retried_then_explained(monkeypatch, tmp_path):
    """503/429 (z. B. Gemini „high demand“): erst still wiederholen, sonst verständlicher Hinweis."""
    monkeypatch.setattr(asst, "RETRY_WAITS", (0.01, 0.01))
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            hits.append(1)
            if len(hits) < 3 or self.server.always_fail:
                raw, code = b'{"error": {"code": 503, "message": "high demand"}}', 503
            else:
                raw, code = json.dumps({"choices": [{"message": {"role": "assistant", "content": "OK"}}]}).encode(), 200
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.always_fail = False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = AiConfig(kind="openai", base_url=f"http://127.0.0.1:{srv.server_address[1]}/v1", model="m")
        assert asst.chat(cfg, [{"role": "user", "content": "x"}])["content"] == "OK" and len(hits) == 3
        srv.always_fail = True
        hits.clear()
        with pytest.raises(AssistantError, match="überlastet"):
            asst.chat(cfg, [{"role": "user", "content": "x"}])
        assert len(hits) == 3                      # 1 + 2 Wiederholungen
        hits.clear()
        with pytest.raises(AssistantError, match="503"):
            asst.test_connection(cfg)              # Verbindungstest wartet nicht
        assert len(hits) == 1
    finally:
        srv.shutdown()


class ModelList:
    """Liefert Modelllisten wie Ollama (/api/tags) bzw. OpenAI-kompatibel (/v1/models, z. B. Gemini)."""

    def __init__(self):
        outer = self
        self.paths = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.paths.append((self.path, dict(self.headers)))
                if self.path == "/api/tags":
                    data = {"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text"}, {"name": "gpt-oss:20b"}]}
                else:
                    data = {"object": "list", "data": [{"id": "models/gemini-3.5-flash"},
                                                       {"id": "models/gemini-embedding-001"},
                                                       {"id": "models/gemini-3-flash-lite"}]}
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


def test_list_models_ollama_and_openai_compatible():
    m = ModelList()
    try:
        assert asst.list_models(AiConfig(kind="ollama", base_url=m.url)) == ["gpt-oss:20b", "qwen3:8b"]
        names = asst.list_models(AiConfig(kind="openai", base_url=m.url + "/v1beta/openai", api_key="k"))
        assert names == ["gemini-3-flash-lite", "gemini-3.5-flash"]          # ohne „models/“, ohne Embedding
        path, headers = m.paths[-1]
        assert path == "/v1beta/openai/models"
        assert {k.lower(): v for k, v in headers.items()}["authorization"] == "Bearer k"
    finally:
        m.server.shutdown()
    with pytest.raises(AssistantError, match="Modellliste"):
        asst.list_models(AiConfig(kind="ollama", base_url="http://127.0.0.1:9"), timeout=2)


def test_gemini_thought_signature_is_sent_back(tmp_path):
    """Gemini 3 über die OpenAI-kompatible Adresse: Signatur des Werkzeugaufrufs unverändert zurückschicken."""
    sig = {"google": {"thought_signature": "c2lnbmF0dXI="}}
    first = call("zeige", {}, 0)
    first["tool_calls"][0]["extra_content"] = sig
    fake = FakeModel([first, {"content": "Kein Projekt."}])
    try:
        a, _ = make(fake, tmp_path)
        a.send("Zeig das Projekt", lambda t: None)
        sent = fake.requests[-1][1]["messages"]
        tc = next(m for m in sent if m.get("tool_calls"))["tool_calls"][0]
        assert tc["extra_content"] == sig
        # andere Dienste bekommen kein zusätzliches Feld
        assert "extra_content" not in json.dumps(fake.requests[0][1])
    finally:
        fake.close()


def test_stage_lines_reach_progress_but_not_the_model(capsys, tmp_path, monkeypatch):
    """Stufenmeldungen (@@…) gehen an die Fortschrittsleiste, nicht ans Modell."""
    from cfd_studio.core import assistant as asst_mod, sim_cli

    sim_cli.say_filter("CFD Studio: @@0.1|0.5|60|Netz erzeugen")
    sim_cli.say_filter("@@0.5|1.0|30|Prüfen")
    sim_cli.say_filter("CFD Studio: normale Meldung")
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "@@0.1|0.5|60|Netz erzeugen" and out[1] == "@@0.5|1.0|30|Prüfen"
    assert "normale Meldung" in out[2]

    class FakeProc:
        stdout = iter(["@@0.1|0.5|60|Netz\n", "NETZ 100 Zellen\n"])

        def wait(self):
            return 0

    monkeypatch.setattr(asst_mod.subprocess, "Popen", lambda *a, **k: FakeProc())
    stages, lines = [], []
    a = Assistant(AiConfig(), root=tmp_path, on_stage=stages.append, on_output=lines.append)
    res = a._sim("netz", [str(tmp_path)])
    assert stages == ["@@0.1|0.5|60|Netz"]
    assert "@@" not in res and "NETZ 100 Zellen" in res and not any("@@" in x for x in lines)


def test_default_processes_is_five_but_capped_by_machine(monkeypatch):
    from cfd_studio.core import resource_manager as rm
    from cfd_studio.solver.cht_case import ChtSetup

    monkeypatch.setattr(rm, "_local_cores", lambda: 6)
    monkeypatch.setattr(rm.os, "cpu_count", lambda: 12)
    assert rm.process_limits()[0] == 6                     # wählbar sind nur physische Kerne
    from cfd_studio.core.sim_cli import check_setup_change
    assert check_setup_change({"prozesse": 12}, {})["n_processes"] == 6
    assert rm.default_processes() == 5
    assert ChtSetup(fluids=[], solids=[], cell_size=0.004).n_processes == 5
    monkeypatch.setattr(rm.os, "cpu_count", lambda: 2)
    assert rm.default_processes() == 2                     # nie mehr als Prozessoren (sonst bricht MPI ab)


def test_cad_data_and_report_from_the_component(tmp_path, step, monkeypatch):
    """Werkzeug „cad“ liefert Maße/Volumen/Masse; der Bericht enthält Bauteilanhang und Bewertung des Assistenten."""
    a = Assistant(AiConfig(), root=tmp_path)
    a.step_path = step
    a.execute("neu", {})
    text = a.execute("cad", {})
    assert "CAD-DATEN" in text and "BAUTEILE" in text and "STRÖMUNGSRÄUME" in text
    assert "body1" in text and "Volumen" in text
    # ohne Lauf klare Meldung statt Absturz
    with pytest.raises(asst.AssistantError, match="keinen Lauf"):
        a.execute("bericht", {})
    # Bericht aus einem nachgestellten Lauf
    from cfd_studio.core import cht_project as cp
    from cfd_studio.geometry.cht_geometry import ChtGeometry
    from cfd_studio.postprocessing import cad_data, cht_results, report
    proj = cp.load(sorted(a.project_dir.glob("*.cfdcht"))[0])
    geo = ChtGeometry.load(proj.geometry_dir())
    head, rows = cad_data.body_table(geo, None)
    assert len(rows) == len(geo.bodies) and head[0] == "Bauteil"
    run = proj.runs_dir() / "lauf1"
    run.mkdir(parents=True)
    monkeypatch.setattr("cfd_studio.core.cht_workflow.read_cht", lambda d: {"fluids": {}, "setup": None})
    monkeypatch.setattr(cht_results, "evaluate", lambda *x, **k: {})
    monkeypatch.setattr(cht_results, "result_rows", lambda s, d: [])
    monkeypatch.setattr(cht_results, "yplus_statistics", lambda *x, **k: [])
    pdf = tmp_path / "b.pdf"
    report.build_cht_report(run, pdf, "Test", geometry=geo, commentary="Erste Zeile\nZweite <Zeile> & mehr")
    assert pdf.stat().st_size > 2000
    PdfReader = pytest.importorskip("pypdf").PdfReader
    txt = "".join(p.extract_text() for p in PdfReader(str(pdf)).pages)
    assert "Bauteile und Geometrie" in txt and "Bewertung und Empfehlungen" in txt and "Zweite <Zeile>" in txt


# ------------------------------------------------------------------ Denken und „Modell geladen halten“ (Ollama)

@pytest.mark.parametrize("think, sent", [
    ("aus", False), ("niedrig", "low"), ("mittel", "medium"), ("hoch", "high"), ("an", True),
    ("standard", None), ("", False), ("Quatsch", False),        # leer/unbekannt -> Standard „aus“
])
def test_ollama_think_setting_is_sent(think, sent, tmp_path):
    """Ollama denkt sonst vor jedem Werkzeugaufruf unsichtbar mit – die Einstellung geht als „think“ mit."""
    fake = FakeModel([{"content": "OK"}], kind="ollama")
    try:
        cfg = AiConfig(kind="ollama", base_url=fake.url, model="m", think=think)
        assert asst.chat(cfg, [{"role": "user", "content": "x"}])["content"] == "OK"
        body = fake.requests[-1][1]
        if sent is None:
            assert "think" not in body
        else:
            assert body["think"] == sent and type(body["think"]) is type(sent)
    finally:
        fake.close()


@pytest.mark.parametrize("keep, sent", [
    ("30m", "30m"), ("2h", "2h"), ("5m", "5m"), ("-1", -1), ("3600", 3600), ("1h30m", "1h30m"),
    ("", None), ("bald", "30m"), ("10 Minuten", "30m"),         # leer = Ollama-Standard; Unsinn -> 30 min
])
def test_ollama_keep_alive_is_sent(keep, sent, tmp_path):
    fake = FakeModel([{"content": "OK"}], kind="ollama")
    try:
        asst.chat(AiConfig(kind="ollama", base_url=fake.url, model="m", keep_alive=keep),
                  [{"role": "user", "content": "x"}])
        body = fake.requests[-1][1]
        assert body.get("keep_alive") == sent and ("keep_alive" in body) is (sent is not None)
    finally:
        fake.close()


def test_think_and_keep_alive_only_for_ollama(tmp_path):
    for kind in ("openai", "azure"):
        fake = FakeModel([{"content": "OK"}])
        try:
            asst.chat(AiConfig(kind=kind, base_url=fake.url + "/v1", model="m", think="hoch", keep_alive="2h"),
                      [{"role": "user", "content": "x"}])
            body = fake.requests[-1][1]
            assert "think" not in body and "keep_alive" not in body, kind
        finally:
            fake.close()


def test_default_config_does_not_think_and_stays_loaded(tmp_path):
    fake = FakeModel([call("teile", {}, ollama=True), {"content": "Fertig."}], kind="ollama")
    try:
        a, _ = make(fake, tmp_path, kind="ollama")
        a.send("Was ist in der Datei?", lambda t: None)
        assert len(fake.requests) == 2
        for _, body, _ in fake.requests:            # jede Runde der Werkzeugschleife
            assert body["think"] is False and body["keep_alive"] == "30m"
    finally:
        fake.close()


class ThinkRejecting:
    """Ollama-Nachbau, der bestimmte „think“-Werte mit 400 ablehnt (altes Modell ohne Denkmodus u. ä.)."""

    def __init__(self, rejects, message='"llama3.2:latest" does not support thinking'):
        self.bodies, outer = [], self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                if "think" in body and rejects(body["think"]):
                    raw, code = json.dumps({"error": message}).encode(), 400
                else:
                    raw, code = json.dumps({"message": {"role": "assistant", "content": "OK"}}).encode(), 200
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.mark.parametrize("think, rejects, tried", [
    ("aus", lambda v: True, [False, None]),                          # Modell ohne Denkmodus: ohne „think“
    ("an", lambda v: True, [True, None]),
    ("hoch", lambda v: isinstance(v, str), ["high", True]),          # keine Stufen: einfach „an“
    ("niedrig", lambda v: True, ["low", True, None]),
    ("aus", lambda v: False, [False]),                               # nichts abgelehnt: nur ein Aufruf
])
def test_rejected_think_value_falls_back(think, rejects, tried):
    srv = ThinkRejecting(rejects)
    try:
        cfg = AiConfig(kind="ollama", base_url=srv.url, model="m", think=think)
        assert asst.chat(cfg, [{"role": "user", "content": "x"}], retry=False)["content"] == "OK"
        assert [b.get("think") for b in srv.bodies] == tried
        assert all(b["keep_alive"] == "30m" for b in srv.bodies)
    finally:
        srv.server.shutdown()


def test_other_bad_request_is_not_hidden():
    """400 aus anderem Grund (z. B. Modell fehlt): kein stilles Wiederholen, Meldung kommt durch."""
    srv = ThinkRejecting(lambda v: True, message='model "gibtsnicht" not found, try pulling it first')
    try:
        with pytest.raises(AssistantError, match="not found"):
            asst.chat(AiConfig(kind="ollama", base_url=srv.url, model="gibtsnicht"),
                      [{"role": "user", "content": "x"}], retry=False)
        assert len(srv.bodies) == 1
    finally:
        srv.server.shutdown()


def test_think_and_keep_alive_settings_round_trip(tmp_path):
    from cfd_studio.app.config import AppSettings, load_settings, save_settings
    cfg = AiConfig.from_settings(AppSettings())
    assert (cfg.think, cfg.keep_alive) == ("aus", "30m")
    save_settings(AppSettings(ai_think="hoch", ai_keep_alive="-1"), tmp_path / "s.json")
    cfg = AiConfig.from_settings(load_settings(tmp_path / "s.json"))
    assert (cfg.think, cfg.keep_alive) == ("hoch", "-1")
    (tmp_path / "alt.json").write_text(json.dumps({"ai_model": "qwen3:14b"}), encoding="utf-8")   # alte Datei
    cfg = AiConfig.from_settings(load_settings(tmp_path / "alt.json"))
    assert (cfg.model, cfg.think, cfg.keep_alive) == ("qwen3:14b", "aus", "30m")


# ------------------------------------------------------------------ Streaming (Antwort läuft Stück für Stück ein)

def make_streaming(fake, tmp_path, kind="openai", **cfg):
    out, pieces = [], []
    a = Assistant(AiConfig(kind=kind, base_url=fake.url + ("/v1" if kind != "ollama" else ""), model="test", **cfg),
                  root=tmp_path / "projekte", on_output=out.append, on_delta=pieces.append)
    return a, pieces


@pytest.mark.parametrize("kind", ["ollama", "openai", "azure"])
def test_streaming_shows_text_piece_by_piece_and_runs_tools(kind, step, tmp_path):
    ollama = kind == "ollama"
    fake = FakeModel([call("teile", {}, 0, ollama=ollama),
                      {"content": "<think>geheim</think>Vier Deckel gefunden: alles da."}], kind=kind)
    try:
        a, pieces = make_streaming(fake, tmp_path, kind=kind)
        a.set_step(step)
        said = []
        assert a.send("Was ist in der Datei?", said.append) == "done"
        assert all(body["stream"] is True for _, body, _ in fake.requests)
        assert len(pieces) > 3 and "".join(pieces).strip() == "Vier Deckel gefunden: alles da."
        assert "geheim" not in "".join(pieces) and "hm" not in "".join(pieces)     # Denken bleibt unsichtbar
        assert said == ["Vier Deckel gefunden: alles da."]                     # fertige Antwort einmal am Ende
        assert "Deckel" in tool_msgs(a)[0]["content"]                          # Werkzeug wirklich ausgeführt
        sent_call = [m for m in fake.requests[1][1]["messages"] if m.get("tool_calls")][0]["tool_calls"][0]
        assert sent_call["function"]["name"] == "teile"
    finally:
        fake.close()


def test_streamed_tool_arguments_are_joined_and_signature_kept(tmp_path):
    """OpenAI streamt Argumente in Teilen; Gemini-Signatur (extra_content) muss erhalten bleiben."""
    sig = {"google": {"thought_signature": "c2lnbmF0dXI="}}
    first = call("darstellung", {"ansicht": "temperatur", "schnitt": "laengs"}, 0)
    first["tool_calls"][0]["extra_content"] = sig
    fake = FakeModel([first])
    try:
        cfg = AiConfig(kind="openai", base_url=fake.url + "/v1", model="m")
        pieces = []
        ans = asst.chat(cfg, [{"role": "user", "content": "x"}], asst.TOOLS, on_delta=pieces.append)
        assert ans["tool_calls"] == [{"id": "c0", "name": "darstellung", "extra_content": sig,
                                      "arguments": {"ansicht": "temperatur", "schnitt": "laengs"}}]
        assert ans["content"] == "" and "".join(pieces) == ""
    finally:
        fake.close()


@pytest.mark.parametrize("text", [
    "<think>abc</think>Hallo Welt", "Hallo <b>fett</b> und a<b", "A<think>x</think>B<think>y</think>C",
    "<think>\n\n</think>\n\nAntwort mit < und > und </th", "Kein Denken hier.", "<thin",
])
def test_think_filter_any_chunking(text):
    """<think>-Abschnitte verschwinden auch, wenn die Marken mitten im Stück getrennt ankommen."""
    want = asst._strip_think(text)
    for n in range(1, len(text) + 1):
        f = asst._ThinkFilter()
        got = "".join(f.feed(text[i:i + n]) for i in range(0, len(text), n)) + f.flush()
        assert got.strip() == want, (n, got)


def test_streaming_can_be_cancelled_mid_answer(tmp_path):
    fake = FakeModel([{"content": "Eins zwei drei vier fünf sechs sieben acht neun zehn."}], kind="ollama")
    try:
        a, pieces = make_streaming(fake, tmp_path, kind="ollama")

        def stop_after_first(p):
            pieces.append(p)
            a.cancel()

        a.on_delta = stop_after_first
        said = []
        assert a.send("Zähl bis zehn", said.append) == "done"
        assert len(pieces) == 1 and said == [pieces[0].strip() + "\n\n(Abgebrochen.)"]
        assert a.history[-1] == {"role": "assistant", "content": said[0]}
    finally:
        fake.close()


def test_stream_error_line_and_broken_stream():
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "Hal"}, "done": False}).encode() + b"\n")
            self.wfile.write(self.server.tail)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = AiConfig(kind="ollama", base_url=f"http://127.0.0.1:{srv.server_address[1]}", model="m")
    try:
        srv.tail = json.dumps({"error": "model runner has unexpectedly stopped"}).encode() + b"\n"
        with pytest.raises(AssistantError, match="unexpectedly stopped"):
            asst.chat(cfg, [{"role": "user", "content": "x"}], on_delta=lambda p: None)
        srv.tail = b"kein JSON\n"
        with pytest.raises(AssistantError, match="Unerwartete Antwort"):
            asst.chat(cfg, [{"role": "user", "content": "x"}], on_delta=lambda p: None)
    finally:
        srv.shutdown()


def test_service_ignoring_stream_still_works():
    """Ein Dienst, der „stream“ nicht kennt und normales JSON schickt: Antwort trotzdem lesen."""
    srv = ThinkRejecting(lambda v: False)                  # antwortet immer mit einem JSON-Block
    try:
        pieces = []
        cfg = AiConfig(kind="ollama", base_url=srv.url, model="m")
        assert asst.chat(cfg, [{"role": "user", "content": "x"}], on_delta=pieces.append)["content"] == "OK"
        assert "".join(pieces) == "OK" and srv.bodies[-1]["stream"] is True
    finally:
        srv.server.shutdown()
    fake = FakeModel([{"content": "OK"}])
    try:
        fake.server.RequestHandlerClass._stream = lambda self, msg: (
            self.send_response(200), self.send_header("Content-Type", "application/json"), self.end_headers(),
            self.wfile.write(json.dumps({"choices": [{"message": {"role": "assistant", "content": "OK"}}]}).encode()))
        pieces = []
        cfg = AiConfig(kind="openai", base_url=fake.url + "/v1", model="m")
        assert asst.chat(cfg, [{"role": "user", "content": "x"}], on_delta=pieces.append)["content"] == "OK"
        assert "".join(pieces) == "OK"
    finally:
        fake.close()


def test_rejected_think_falls_back_while_streaming():
    srv = ThinkRejecting(lambda v: True)
    try:
        pieces = []
        cfg = AiConfig(kind="ollama", base_url=srv.url, model="m", think="niedrig")
        assert asst.chat(cfg, [{"role": "user", "content": "x"}], on_delta=pieces.append)["content"] == "OK"
        assert [b.get("think") for b in srv.bodies] == ["low", True, None] and "".join(pieces) == "OK"
    finally:
        srv.server.shutdown()


def test_streaming_can_be_switched_off(tmp_path):
    fake = FakeModel([{"content": "Hallo."}], kind="ollama")
    try:
        a, pieces = make_streaming(fake, tmp_path, kind="ollama", stream=False)
        said = []
        a.send("Hi", said.append)
        assert fake.requests[-1][1]["stream"] is False and pieces == [] and said == ["Hallo."]
    finally:
        fake.close()


def test_stream_setting_round_trip(tmp_path):
    from cfd_studio.app.config import AppSettings, load_settings, save_settings
    assert AiConfig.from_settings(AppSettings()).stream is True
    save_settings(AppSettings(ai_stream=False), tmp_path / "s.json")
    assert AiConfig.from_settings(load_settings(tmp_path / "s.json")).stream is False
