"""Lokale CFD Studio API. Nur fuer 127.0.0.1, nicht ins Internet freigeben."""
import json, os, re, subprocess, sys, threading, uuid
from pathlib import Path
from fastapi import FastAPI, File, UploadFile, HTTPException
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / '.venv' / 'Scripts' / 'python.exe'
if not PYTHON.is_file() and sys.platform != 'win32':      # Linux/WSL: venv-Python oder das laufende Python
    PYTHON = ROOT / '.venv' / 'bin' / 'python'
    if not PYTHON.is_file():
        PYTHON = Path(sys.executable)
SIM = ROOT / '.claude' / 'skills' / 'cfd-simulation' / 'scripts' / 'sim.py'
DATA = ROOT / 'api_projekte'
DATA.mkdir(exist_ok=True)
app = FastAPI(title='CFD Studio lokale API', version='0.2.0')
lock = threading.Lock()
jobs = {}
active = {'id': None}

def ensure_install():
    if not PYTHON.is_file() or not SIM.is_file():
        raise HTTPException(503, 'Python-Umgebung oder sim.py fehlt. Bitte Installationsanleitung pruefen.')

def folder_for(pid):
    if not re.fullmatch(r'[a-f0-9]{32}', pid):
        raise HTTPException(400, 'Ungueltige Projekt-ID')
    folder = DATA / pid
    if not folder.is_dir():
        raise HTTPException(404, 'Projekt nicht gefunden')
    return folder

class RunRequest(BaseModel):
    command: str
    symmetry: str = 'none'
    openfoam: bool = False
    iterations: int | None = Field(default=None, ge=1, le=100000)
    element_mm: float | None = Field(default=None, gt=0.5, le=50)   # festigkeit: Elementgroesse in mm
    ausschnitt: list[str] | None = None                             # festigkeit: z. B. ["z", "-200", "-50"]
    schweissen: bool = False                                        # festigkeit: gleiche Metalle als Schweissnaht

@app.get('/health')
def health():
    return {'status':'ok', 'running_job': active['id']}

@app.post('/projects')
async def upload_step(file: UploadFile = File(...)):
    if not file.filename or Path(file.filename).suffix.lower() not in ('.step','.stp'):
        raise HTTPException(400, 'Nur .step oder .stp erlaubt')
    pid = uuid.uuid4().hex
    folder = DATA / pid
    folder.mkdir()
    target = folder / 'modell.step'
    size = 0
    try:
        with target.open('wb') as f:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 200 * 1024 * 1024:
                    raise HTTPException(413, 'Maximal 200 MB')
                f.write(chunk)
        if not size:
            raise HTTPException(400, 'Leere Datei')
    except Exception:
        target.unlink(missing_ok=True)
        folder.rmdir()
        raise
    return {'project_id':pid, 'file':'modell.step', 'bytes':size}

@app.post('/projects/{pid}/setup')
def setup_file(pid: str, configuration: dict):
    folder = folder_for(pid)
    path = folder / 'aenderung.json'
    path.write_text(json.dumps(configuration, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'saved':True, 'next':'POST /projects/{pid}/run mit command setup'}

@app.post('/projects/{pid}/run')
def start(pid: str, req: RunRequest):
    folder = folder_for(pid)
    ensure_install()
    allowed = {'teile','neu','zeige','setup','netz','netzbilder','rechnen','ergebnis','festigkeit'}
    if req.command not in allowed:
        raise HTTPException(400, 'Befehl nicht erlaubt')
    project = folder / 'projekt'
    args = [str(PYTHON), str(SIM), req.command]
    if req.command == 'teile':
        args += [str(folder / 'modell.step')]
    elif req.command == 'neu':
        if req.symmetry not in ('none','x-','x+','y-','y+','z-','z+'):
            raise HTTPException(400, 'Ungueltige Symmetrie')
        if project.exists():
            raise HTTPException(409, 'Projekt existiert bereits')
        args += [str(project), str(folder / 'modell.step'), '--symmetrie', req.symmetry]
    else:
        if not project.exists():
            raise HTTPException(409, 'Zuerst neu ausfuehren')
        args += [str(project)]
        if req.command == 'setup':
            config = folder / 'aenderung.json'
            if not config.is_file():
                raise HTTPException(409, 'Zuerst Setup-JSON hochladen')
            args.append(str(config))
        if req.command == 'rechnen':
            if req.openfoam: args.append('--openfoam')
            if req.iterations: args += ['--iterationen', str(req.iterations)]
        if req.command == 'festigkeit':
            if req.element_mm: args += ['--element', str(req.element_mm)]
            if req.ausschnitt:
                a = req.ausschnitt
                if len(a) != 3 or a[0] not in ('x','y','z'):
                    raise HTTPException(400, 'ausschnitt: ["z", von_mm, bis_mm]')
                try:
                    lo, hi = float(a[1]), float(a[2])
                except ValueError:
                    raise HTTPException(400, 'ausschnitt: von und bis in mm als Zahlen')
                args += ['--ausschnitt', a[0], str(lo), str(hi)]
            if req.schweissen: args.append('--schweissen')
    with lock:
        if active['id'] is not None:
            raise HTTPException(409, 'Ein anderer Auftrag laeuft bereits')
        jid = uuid.uuid4().hex
        active['id'] = jid
        jobs[jid] = {'id':jid,'project_id':pid,'command':req.command,'status':'running','returncode':None}
    def worker():
        try:
            env = os.environ.copy()
            env['PYTHONPATH'] = str(ROOT) + os.pathsep + env.get('PYTHONPATH','')
            env['PYTHONUNBUFFERED'] = '1'          # Fortschritt sofort im log_tail
            log = folder / (jid + '.log')
            with log.open('w', encoding='utf-8', errors='replace') as out:
                proc = subprocess.run(args, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT, check=False)
            with lock:
                jobs[jid]['returncode'] = proc.returncode
                jobs[jid]['status'] = 'finished' if proc.returncode == 0 else 'failed'
        except Exception as exc:
            with lock:
                jobs[jid]['status'] = 'failed'
                jobs[jid]['error'] = str(exc)
        finally:
            with lock:
                active['id'] = None
    threading.Thread(target=worker, daemon=True).start()
    return {'job_id':jid, 'status':'running'}

@app.get('/jobs/{jid}')
def status(jid: str):
    if jid not in jobs: raise HTTPException(404, 'Auftrag nicht gefunden')
    job = jobs[jid].copy()
    log = DATA / job['project_id'] / (jid + '.log')
    if log.is_file():
        with log.open('rb') as f:
            f.seek(max(0, log.stat().st_size - 20000))
            job['log_tail'] = f.read().decode('utf-8', errors='replace')[-16000:]
    return job
