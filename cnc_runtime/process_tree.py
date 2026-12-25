"""Own only the processor process tree; close drains descendants on both platforms."""
import os
import signal
import subprocess


class ProcessTree:
    def __init__(self,argv,**kwargs):
        self.job=None
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes as w
            k=ctypes.WinDLL('kernel32',use_last_error=True);self.kernel=k
            class Basic(ctypes.Structure):
                _fields_=[('ProcessTime',ctypes.c_int64),('JobTime',ctypes.c_int64),('Flags',w.DWORD),
                          ('Min',ctypes.c_size_t),('Max',ctypes.c_size_t),('Active',w.DWORD),
                          ('Affinity',ctypes.c_size_t),('Priority',w.DWORD),('Scheduling',w.DWORD)]
            class IO(ctypes.Structure):
                _fields_=[(name,ctypes.c_uint64) for name in ('ReadOps','WriteOps','OtherOps','ReadBytes','WriteBytes','OtherBytes')]
            class Extended(ctypes.Structure):
                _fields_=[('Basic',Basic),('IO',IO),('ProcessMemory',ctypes.c_size_t),('JobMemory',ctypes.c_size_t),
                          ('PeakProcess',ctypes.c_size_t),('PeakJob',ctypes.c_size_t)]
            k.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR];k.CreateJobObjectW.restype=w.HANDLE
            k.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD]
            k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
            k.CloseHandle.argtypes=[w.HANDLE]
            self.job=k.CreateJobObjectW(None,None)
            info=Extended();info.Basic.Flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.job or not k.SetInformationJobObject(self.job,9,ctypes.byref(info),ctypes.sizeof(info)):
                self.close();raise ctypes.WinError(ctypes.get_last_error())
            try:
                self.process=subprocess.Popen(argv,creationflags=4,**kwargs) # CREATE_SUSPENDED: no unowned spawn window
                if not k.AssignProcessToJobObject(self.job,w.HANDLE(int(self.process._handle))):raise ctypes.WinError(ctypes.get_last_error())
                nt=ctypes.WinDLL('ntdll');nt.NtResumeProcess.argtypes=[w.HANDLE];nt.NtResumeProcess.restype=ctypes.c_long
                if nt.NtResumeProcess(w.HANDLE(int(self.process._handle)))!=0:raise OSError('Cannot resume owned processor')
            except Exception:
                if hasattr(self,'process'):self.process.kill();self.process.wait()
                self.close();raise
        else:
            self.process=subprocess.Popen(argv,start_new_session=True,**kwargs)
    def close(self):
        if os.name=='nt':
            if self.job:self.kernel.CloseHandle(self.job);self.job=None
        elif hasattr(self,'process'):
            try:os.killpg(self.process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
