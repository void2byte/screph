"""Restricted local stdin/stdout receiver: prepared baked G-code only; NEVER run."""

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # an exported CNC Runtime has no received changes
    else:
        activate_worker()

from .storage import data_directory
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from .controllers import LinuxCNC
from .axis_preview import open_axis
from .toolpath import parse
from .target_platform import validate_target, export_dialect

ROOT=Path(__file__).resolve().parent / "assets"
SIM_HASHES={"sim.ini":"0a2667c400ab23ebf56fd15dcd4031b2f21bcf139be45cfb421b05f57a660d59",
            "sim.hal":"757812d54a6821d0bb9fed526d61c139f7dbfe6d15b71fa4f83f0e8a9f8f3f68"}

def qualify_sim(ini):
    root=ROOT/"sim_linuxcnc"
    if Path(ini).resolve()!= (root/"sim.ini").resolve():
        raise ValueError("SIM требует поставленную изолированную sim.ini")
    for name,digest in SIM_HASHES.items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
            raise ValueError("SIM конфигурация изменена; требуется новая квалификация")
    return {"isolated_sim":True,"hardware_hal":False,"config_sha256":dict(SIM_HASHES)}

def validate_fresh(request):
    import math
    remaining=request['valid_until_monotonic']-time.monotonic()
    if not math.isfinite(remaining) or not 0<remaining<=.8:
        raise ValueError('Предложение просрочено / неверный clock domain')


def validate_receiver_target(request):
    dialect=export_dialect(request["target"])
    if dialect!="linuxcnc" and request["mode"] not in ("teaching","folder"):
        raise ValueError("Платформа CNC доступна только для offline/teaching")
    return dialect


def validate(request,*,fresh=True):
    expected={"schema","target","revision","program","sha256","mode","axes","synthetic","valid_until_monotonic"}
    if request.get("mode")=="folder":expected.add("output_directory")
    if set(request)!=expected or request["schema"]!=2:
        raise ValueError("Неверный контракт Apply")
    if request["mode"] not in ("teaching","local","sim","folder"):raise ValueError("Приёмник не поддерживается")
    dialect=validate_receiver_target(request)
    if not isinstance(request["revision"],str) or len(request["revision"])!=64 or any(c not in "0123456789abcdef" for c in request["revision"]):
        raise ValueError("Ревизия")
    program=request["program"]
    if not isinstance(program,str) or len(program)>8_000_000:raise ValueError("Размер программы")
    data=program.encode("utf-8")
    if hashlib.sha256(data).hexdigest()!=request["sha256"]:raise ValueError("Хэш программы")
    # Only this single baked coordinate mode; G10/G68/G92 or extra offsets rejected by parser.
    from .batch_export import HEADER,validate_program
    if program.startswith(HEADER+"\n"):
        if request["mode"] not in ("teaching","folder"):raise ValueError("Batch разрешён только offline/teaching")
        validate_program(program,request["target"])
    else:
        if dialect!="linuxcnc":raise ValueError("NcStudio требует проверенную batch программу")
        if program.count("G54 G91.1\n")!=1:raise ValueError("Требуется baked G54 G91.1")
        parse(program.replace("G54 G91.1\n","G91.1\n"))
    import math
    if len(request["axes"])!=3 or not all(math.isfinite(x) for x in request["axes"]):
        raise ValueError("XYZ съёмки")
    if not isinstance(request["synthetic"],bool):raise ValueError("Происхождение")
    if request["mode"]=="local" and request["synthetic"]:
        raise ValueError("Synthetic запрещён физическому контроллеру")
    if fresh:validate_fresh(request)
    return data

def receive(request,*,prepared_data=None):
    validate_receiver_target(request)
    data=validate(request) if prepared_data is None else prepared_data
    validate_fresh(request)
    mode=request["mode"]
    qualification={}
    controller=None
    if mode not in ("teaching","folder"):
        controller=LinuxCNC()
        s=controller.stat;a=controller.api;s.poll()
        if mode=="sim":
            qualification=qualify_sim(s.ini_filename)
        elif Path(s.ini_filename).resolve()==(ROOT/"sim_linuxcnc/sim.ini").resolve():
            raise ValueError("Выберите явно учебный LinuxCNC SIM")
        # Mode switch only at idle, never power, reset or home.
        if s.estop or not s.enabled or s.task_state!=a.STATE_ON:
            raise ValueError("ESTOP/power: оператор настраивает контроллер отдельно")
        if s.interp_state!=a.INTERP_IDLE or s.exec_state!=a.EXEC_DONE or s.queue:
            raise ValueError("Контроллер занят")
        if s.task_mode!=a.MODE_MDI:
            controller.command.mode(a.MODE_MDI)
            if controller.command.wait_complete(5)!=a.RCS_DONE:raise RuntimeError("Mode outcome unknown")
        controller.check(request["axes"])
    folder=Path(request["output_directory"]) if mode=="folder" else Path(os.environ.get("CNCVISION_PREPARED_DIRECTORY",str(data_directory()/"prepared")))
    if mode=="folder":
        if not folder.is_absolute() or not folder.is_dir():raise ValueError("Папка получателя недоступна")
    else:folder.mkdir(exist_ok=True)
    suffix=".ngc" if request["target"]["platform_id"]=="linuxcnc" else ".nc"
    file=folder/(request["revision"]+"-"+request["sha256"]+suffix)
    try:
        import tempfile
        fd,temp=tempfile.mkstemp(prefix=".preparing-",dir=folder)
        try:
            with os.fdopen(fd,"wb") as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            validate_fresh(request)
            if file.exists():
                if file.read_bytes()!=data:raise RuntimeError("Immutable prepared file changed")
                os.unlink(temp)
            else:os.replace(temp,file)
        finally:
            if os.path.exists(temp):os.unlink(temp)
    except FileExistsError:
        if file.read_bytes()!=data:raise RuntimeError("Immutable prepared file changed")
    file.chmod(0o444)
    # Persist dispatch claim before native effect. Unknown outcomes are never automatically retried.
    claim=folder/(request["revision"]+".claim.json")
    with claim.open("x",encoding="utf-8") as stream:
        json.dump({"revision":request["revision"],"sha256":request["sha256"],"target":request["target"],"mode":mode,"status":"dispatch_claimed"},stream)
    receipt={"schema":2,"target":validate_target(request["target"]),"revision":request["revision"],"sha256":request["sha256"],
             "file":str(file),"receiver":mode,"synthetic":request["synthetic"],
             "program_started":False,**qualification}
    if mode=="folder":
        receipt.update(status="file_prepared",loaded=False,
                       message="Файл подготовлен — откройте в контроллере")
    elif mode=="teaching":
        receipt.update(status="teaching_accepted",loaded=False,
                       message="УЧЕБНЫЙ приёмник; не подтверждение LinuxCNC")
    else:
        try:
            controller.check(request["axes"])
            if time.monotonic()>request["valid_until_monotonic"]:raise ValueError("Поза просрочена до native dispatch")
            result=open_axis(file)
            controller.check(request["axes"])
            receipt.update(result,status="loaded")
        except Exception as e:
            receipt.update(status="unknown_or_not_performed",loaded=False,error=str(e))
            claim.with_suffix(".receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
            raise
    claim.with_suffix(".receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    return receipt

def main():
    timing={}
    try:
        prepared=None
        if sys.argv[1:]==["--ready"]:
            print(json.dumps({"boot":1}),flush=True)
            raw=sys.stdin.buffer.readline(10_000_001)
            if len(raw)>10_000_000:raise ValueError('Prepare request too large')
            stage=json.loads(raw)
            if set(stage)!={'prepare'}:raise ValueError('Prepare phase required')
            request=stage['prepare'];prepared=validate(request,fresh=False)
            print(json.dumps({'prepared':1,'revision':request['revision'],'sha256':request['sha256'],'target':request['target']}),flush=True)
            commit=json.loads(sys.stdin.buffer.readline(2049))
            timing['received_monotonic']=time.monotonic()
            if set(commit)!={'commit'} or set(commit['commit'])!={'revision','sha256','target','valid_until_monotonic'}:
                raise ValueError('Commit phase required')
            commit=commit['commit']
            if commit['revision']!=request['revision'] or commit['sha256']!=request['sha256']:raise ValueError('Commit differs from staged program')
            if commit['target']!=request['target']:raise ValueError('Commit differs from staged target')
            request={**request,'valid_until_monotonic':commit['valid_until_monotonic']}
        else:
            raw=sys.stdin.buffer.read(10_000_001)
            timing['received_monotonic']=time.monotonic()
            if len(raw)>10_000_000:raise ValueError("Request too large")
            request=json.loads(raw)
        timing['valid_until_monotonic']=request.get('valid_until_monotonic')
        receipt=receive(request,prepared_data=prepared)
        receipt['timing']={**timing,'completed_monotonic':time.monotonic()}
        print(json.dumps(receipt,ensure_ascii=True));return 0
    except Exception as e:
        print(json.dumps({"status":"unknown_or_not_performed","loaded":False,"error":str(e),"timing":{**timing,'failed_monotonic':time.monotonic()}},ensure_ascii=True))
        return 1

if __name__=="__main__":raise SystemExit(main())
