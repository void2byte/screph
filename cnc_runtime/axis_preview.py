"""Local AXIS preview only. Never selects power, mode, home or auto-run."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from screph_process.messages import translate

def status():
    if not sys.platform.startswith("linux"):
        raise RuntimeError("LinuxCNC/AXIS доступен только на Linux; перенесите .ngc и .ngc.json на Linux и выполните python3 -m cnc_runtime.axis_preview open /absolute/path/file.ngc")
    import linuxcnc
    s=linuxcnc.stat()
    s.poll()
    return s,linuxcnc

def open_axis(filename):
    path=Path(filename).expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in (".ngc",".nc"):
        raise ValueError("Нужен локальный файл .ngc/.nc")
    s,a=status()
    if s.interp_state!=a.INTERP_IDLE:
        raise RuntimeError("Контроллер не IDLE; загрузка запрещена")
    exe=shutil.which("axis-remote")
    if not exe:raise RuntimeError("axis-remote не найден в PATH")
    errors=a.error_channel()
    prior=errors.poll()
    if prior:
        raise RuntimeError(translate(
            "ModeMessages",
            "LinuxCNC сообщил ошибку/сообщение до загрузки: {prior}; проверьте AXIS вручную",
        ).format(prior=prior))
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    # Native AXIS command, no shell, no run flag; same user and DISPLAY required.
    result=subprocess.run([exe,str(path)],capture_output=True,text=True,timeout=10)
    if result.returncode:
        raise RuntimeError(f"axis-remote rc={result.returncode}: {result.stderr or result.stdout}")
    deadline=time.monotonic()+5
    while True:
        s.poll()
        error=errors.poll()
        if error:raise RuntimeError(translate(
            "ModeMessages",
            "LinuxCNC при загрузке: {error}",
        ).format(error=error))
        if s.file and Path(s.file).resolve()==path:break
        if time.monotonic()>=deadline:raise RuntimeError("AXIS не подтвердил путь загруженного файла; не повторяйте автоматически")
        time.sleep(.1)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
        raise RuntimeError("Файл изменился при загрузке")
    return {"loaded":True,"file":str(path),"sha256":digest,"program_started":False,
            "preview_geometry_verified":False,"stdout":result.stdout,"stderr":result.stderr}

def main():
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["open","status"])
    p.add_argument("file",nargs="?")
    p.add_argument("--output")
    args=p.parse_args()
    try:
        if args.action=="open":
            if not args.file:raise ValueError("Укажите файл")
            receipt=open_axis(args.file)
        else:
            s,a=status()
            receipt={k:getattr(s,k) for k in ("file","task_state","task_mode","interp_state","enabled","estop","homed","actual_position","g5x_offset","rotation_xy")}
        receipt["passed"]=True
    except Exception as e:
        receipt={"passed":False,"error":str(e)}
    text=json.dumps(receipt,ensure_ascii=False,indent=2)
    if args.output:Path(args.output).write_text(text,encoding="utf-8")
    print(text)
    return 0 if receipt["passed"] else 1

if __name__=="__main__":raise SystemExit(main())
