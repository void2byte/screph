"""Optional LinuxCNC MDI adapter. Never power on, reset ESTOP or start a program."""
import sys
import math
import time

class LinuxCNC:
    def __init__(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("LinuxCNC недоступен на Windows; используйте экспорт")
        try:
            import linuxcnc
        except ImportError as e:
            raise RuntimeError("Нужен штатный модуль linuxcnc на компьютере контроллера") from e
        self.api=linuxcnc
        self.stat=linuxcnc.stat()
        self.command=linuxcnc.command()
        self.uncertain=False

    def check(self, acquisition_axes, tolerance=0.05):
        if self.uncertain:
            raise RuntimeError("Предыдущий исход неизвестен. Повтор запрещён; проверьте станок вручную и перезапустите приложение")
        a=self.api
        s=self.stat
        s.poll()
        if s.estop or not s.enabled or s.task_state!=a.STATE_ON:
            raise ValueError("ESTOP/станок выключен. Автоматическое включение запрещено")
        if s.interp_state!=a.INTERP_IDLE or s.task_mode!=a.MODE_MDI or s.exec_state!=a.EXEC_DONE or s.queue!=0:
            raise ValueError("Требуются IDLE и уже выбранный оператором MDI")
        if s.kinematics_type!=a.KINEMATICS_IDENTITY or s.joints!=3 or s.axis_mask!=7:
            raise ValueError("Поддерживается только identity XYZ, три сустава/оси")
        if len(s.homed)<3 or not all(s.homed[:3]):
            raise ValueError("XYZ не прошли homing")
        if abs(s.linear_units-1)>1e-6 or 210 not in s.gcodes:
            raise ValueError("Нужны машинные мм и G21")
        if any(abs(v)>1e-8 for v in s.g92_offset) or abs(s.rotation_xy)>1e-8:
            raise ValueError("Остаточные G92/G52 или поворот")
        if 400 not in s.gcodes or 490 not in s.gcodes:
            raise ValueError("Требуются G40/G49, без коррекции радиуса/длины")
        if any(abs(v)>1e-8 for v in s.tool_offset):
            raise ValueError("Остаточное смещение инструмента")
        if any(abs(v)>1e-8 for v in s.g5x_offset):
            raise ValueError("До применения вручную очистите текущие смещения G5x, включая Z")
        if s.g5x_index!=1:
            raise ValueError("Оператор должен выбрать G54")
        if 900 not in s.gcodes or 170 not in s.gcodes:
            raise ValueError("Требуются G90 и G17")
        if any(abs(s.actual_position[i]-acquisition_axes[i])>tolerance for i in range(3)):
            raise ValueError("Оси не в фиксированной позиции съёмки")
        if getattr(s,"inpos",False) is not True and getattr(s,"inpos",0)!=1:
            raise ValueError("Оси движутся")
        return True

    def apply(self, pose, profile, gate, rev, z_offset_mm, confirmed=False):
        if not confirmed: raise ValueError("Нет подтверждения оператора")
        if profile.calibration.purpose!="physical": raise ValueError("Синтетическая калибровка запрещена")
        if not math.isfinite(z_offset_mm): raise ValueError("Z отдельно")
        fresh=gate.require(rev)
        if fresh is not pose: raise ValueError("Поза устарела")
        self.check(profile.calibration.acquisition_axes_mm)
        # Revalidate pose immediately before dispatch; no retries after unknown outcome.
        gate.require(rev)
        self.uncertain=True
        try:
            self.command.mdi(f"G10 L2 P1 X{pose.x:.6f} Y{pose.y:.6f} Z{z_offset_mm:.6f} R{pose.angle:.6f}")
            result=self.command.wait_complete(5)
        finally:
            gate.reset()
        if result!=self.api.RCS_DONE:
            raise RuntimeError("Исход MDI неизвестен: НЕ повторять; проверить смещения вручную")
        self.stat.poll()
        expected=[pose.x,pose.y,z_offset_mm]
        if any(abs(self.stat.g5x_offset[i]-expected[i])>0.001 for i in range(3)) or abs(self.stat.rotation_xy-pose.angle)>0.001:
            raise RuntimeError("Проверка результата не пройдена; проверить контроллер вручную")
        self.uncertain=False
        return {"applied":True,"program_started":False}
