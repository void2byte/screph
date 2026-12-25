"""Pixel -> machine XY mapping, explicitly for one fixed acquisition pose/plane."""
from dataclasses import dataclass, field, asdict
import json
import math
import cv2
import numpy as np

@dataclass
class Calibration:
    pixel_points: list
    machine_points: list
    table_z_mm: float = 0.0
    acquisition_axes_mm: list = field(default_factory=lambda: [0., 0., 0.])
    image_size: list = field(default_factory=lambda: [800, 600])
    units: str = "mm"
    distortion_mode: str = "rectified_or_negligible"
    max_error_mm: float = 0.5
    purpose: str = "physical"
    check_pixels: list = field(default_factory=list)
    check_machine: list = field(default_factory=list)

    stock_height_mm: float = 0.0
    camera_model: dict = field(default_factory=dict)
    height_validation: dict = field(default_factory=dict)
    advanced_source: dict = field(default_factory=dict)

    def qualify_height(self, points=None):
        """Independent raw pixel / measured XYZ checks, never fit points."""
        from dataclasses import replace
        v=self.height_validation
        if not self.camera_model or v.get("schema") != 1 or v.get("independent") is not True:
            raise ValueError("Нужны независимые 3D контрольные точки и полная модель камеры")
        self.camera_parameters()
        a=np.asarray(v.get("points"),float)
        bounds=np.asarray(v.get("area_mm"),float)
        limits=np.asarray(v.get("height_range_mm"),float)
        tolerance=float(v.get("tolerance_mm",0))
        uncertainty=float(v.get("height_uncertainty_mm",-1))
        reserve=float(v.get("reserve_mm",-1))
        if (a.ndim!=2 or a.shape[1]!=5 or len(a)<8 or bounds.shape!=(4,)
            or limits.shape!=(2,) or not all(np.isfinite(x).all() for x in (a,bounds,limits))
            or not np.isfinite([tolerance,uncertainty,reserve]).all()
            or tolerance<=0 or min(uncertainty,reserve)<0 or limits[0]<0
            or limits[1]<=limits[0] or np.any(bounds[2:]<=bounds[:2])):
            raise ValueError("Некорректная область/диапазон/контроль XYZ")
        if (not limits[0]<=self.stock_height_mm<=limits[1]
            or max(0.,self.stock_height_mm-uncertainty)<limits[0]
            or self.stock_height_mm+uncertainty>limits[1]):
            raise ValueError("Высота с погрешностью задания вне квалифицированного диапазона")
        if np.any(a[:,4]<limits[0]) or np.any(a[:,4]>limits[1]):
            raise ValueError("Контрольная высота вне заявленного диапазона")
        if np.any(a[:,:2]<0) or np.any(a[:,:2]>=self.image_size):
            raise ValueError("Контроль вне кадра")
        corners=np.array([[bounds[0],bounds[1]],[bounds[2],bounds[1]],
                          [bounds[2],bounds[3]],[bounds[0],bounds[3]]],float)
        if self.advanced_source:
            polygon=np.asarray(self.advanced_source["working_polygon_plane_mm"],np.float32)
            if any(cv2.pointPolygonTest(polygon,tuple(p),False)<0 for p in corners):
                raise ValueError("Область вне исходной рабочей границы")
        # Checks at BOTH endpoint heights must surround the declared working area.
        for z in limits:
            level=a[np.isclose(a[:,4],z,atol=1e-8,rtol=0)]
            if len(level)<4:raise ValueError("Нужны >=4 контроля на каждой границе высоты")
            hull=cv2.convexHull(level[:,2:4].astype(np.float32))
            if any(cv2.pointPolygonTest(hull,tuple(p),False)<0 for p in corners):
                raise ValueError("Контрольные точки не охватывают область")
        residual=0.
        for u,w,x,y,z in a:
            measured=replace(self,stock_height_mm=float(z)).transform([[u,w]])[0]
            residual=max(residual,float(np.linalg.norm(measured-[x,y])))
        if residual>tolerance:raise ValueError("Ошибка независимой 3D проверки превышает допуск")
        if points is not None:
            xy=np.asarray(points,float).reshape(-1,2)
            if not np.isfinite(xy).all() or np.any(xy<bounds[:2]) or np.any(xy>bounds[2:]):
                raise ValueError("Геометрия вне квалифицированной области")
        # Ray-plane XY is affine in height: endpoint ray slope bounds sensitivity.
        sensitivity=0.
        for z in limits:
            plane=replace(self,stock_height_mm=float(z))
            pixels=plane.transform(corners,True)
            near=replace(self,stock_height_mm=float(z+1)).transform(pixels)
            sensitivity=max(sensitivity,float(np.max(np.linalg.norm(near-corners,axis=1))))
        return {"residual_mm":residual,"height_sensitivity_mm_per_mm":sensitivity,
                "height_budget_mm":sensitivity*uncertainty+reserve,
                "area_mm":bounds.tolist(),"height_range_mm":limits.tolist()}


    @property
    def plane_z_mm(self):
        return self.table_z_mm

    @plane_z_mm.setter
    def plane_z_mm(self, value):
        self.table_z_mm = value

    def working_z(self, source_zero, offset=0):
        if source_zero not in ("stock_top", "table") or not math.isfinite(offset):
            raise ValueError("Укажите ноль G-code и конечное смещение")
        if not math.isfinite(self.stock_height_mm) or self.stock_height_mm < 0:
            raise ValueError("Некорректная высота")
        return self.table_z_mm + (self.stock_height_mm if source_zero == "stock_top" else 0) + offset

    def camera_parameters(self):
        m=self.camera_model
        K=np.asarray(m["K"],float); D=np.asarray(m["D"],float)
        T=np.asarray(m["T_camera_from_plane"],float)
        if K.shape!=(3,3) or T.shape!=(4,4) or D.size not in (4,5,8,12,14):
            raise ValueError("Размер K/D/T")
        if not all(np.isfinite(x).all() for x in (K,D,T)) or min(K[0,0],K[1,1])<=0 or abs(np.linalg.det(K))<1e-12:
            raise ValueError("Некорректная оптика")
        R=T[:3,:3]
        if not np.allclose(K[2],[0,0,1]) or not np.allclose(T[3],[0,0,0,1]) or not np.allclose(R.T@R,np.eye(3),atol=1e-6) or not np.isclose(np.linalg.det(R),1):
            raise ValueError("Некорректная система координат")
        if list(m["image_size"])!=list(self.image_size):
            raise ValueError("Размер модели не совпадает с кадром")
        return K,D,R,T[:3,3]

    @classmethod
    def from_advanced(cls, document, table_z_mm, axes, image_size):
        if document.get("schema")!="screph.camera-calibration-advanced" or document.get("task")!="plane":
            raise ValueError("Нужен advanced measurement plane")
        import hashlib
        import uuid
        official = "digest_contract" not in document
        if official:
            if set(document) != {"schema","version","id","revision","task","result","digest"}:
                raise ValueError("Некорректный официальный envelope")
            uuid.UUID(document["id"])
            if type(document["revision"]) is not int or document["revision"] <= 0:
                raise ValueError("Некорректная revision")
        if type(document.get("version")) is not int or document["version"] != 1 or (not official and document.get("digest_contract")!="cncvision.canonical-json-v1"):
            raise ValueError("Неподдержанная версия advanced; загрузите профиль камеры и независимый контроль")
        payload={k:v for k,v in document.items() if k!="digest"}
        canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
        if document.get("digest") != hashlib.sha256(canonical).hexdigest():
            raise ValueError("Digest advanced не совпадает (локальный canonical-v1)")
        r=document["result"]
        if r.get("qualified") is not True:
            raise ValueError("Advanced не квалифицирован; требуется независимая проверка")
        if r.get("units")!="mm" or r.get("input_space")!="raw_image_px" or r.get("frame")!="measurement_plane":
            raise ValueError("Нужны mm/raw_image_px/measurement_plane")
        H=np.asarray(r["H_plane_from_corrected_px"],float)
        if H.shape!=(3,3) or not np.isfinite(H).all() or abs(np.linalg.det(H))<1e-14:
            raise ValueError("Некорректная H")
        if official:
            if r.get("image_size") != list(image_size) or r["lens"].get("model") != "pinhole_brown5":
                raise ValueError("Неподдержанный размер/модель оптики")
            if r.get("axis_convention") != "right-handed plane XY; Z normal; origin from control coordinates":
                raise ValueError("Неподдержанные направления осей")
        w,h=image_size
        pixels=np.array([[0,0],[w,0],[w,h],[0,h]],float)
        machine=cv2.perspectiveTransform(pixels[None],H)[0]
        c=cls(pixels.tolist(),machine.tolist(),table_z_mm,axes,image_size,
              camera_model={**r["lens"],"T_camera_from_plane":r["T_camera_from_plane"]})
        K,D,R,t=c.camera_parameters()
        expected=np.linalg.inv(K @ np.column_stack([R[:,:2],t]))
        grid=np.asarray(r.get("working_polygon_corrected_px",pixels),float)
        polygon=np.asarray(r.get("working_polygon_plane_mm",machine),float)
        if grid.shape!=(4,2) or polygon.shape!=(4,2) or not np.isfinite(grid).all() or not np.isfinite(polygon).all() or np.any(grid<0) or np.any(grid>[w,h]) or not cv2.isContourConvex(polygon.astype(np.float32)) or abs(cv2.contourArea(polygon.astype(np.float32)))<1:
            raise ValueError("Некорректная рабочая граница")
        delta=np.linalg.norm(cv2.perspectiveTransform(grid[None],H)[0]-
                             cv2.perspectiveTransform(grid[None],expected)[0],axis=1)
        if not np.isfinite(delta).all():
            raise ValueError("Вырожденная проекция H/pose")
        if not official and delta.max()>c.max_error_mm:
            raise ValueError("H и K/поза не согласованы в пределах 0.5 мм")
        if official:
            c.advanced_source={"artifact":json.loads(json.dumps(document)),
                "H_pose_vertex_delta_mm":delta.tolist(),
                "status":"requires_independent_3d_qualification",
                "working_polygon_plane_mm":polygon.tolist()}
            # Check that the declared plane is in front of the camera.
            c.transform(grid)
        # Synthetic H corners are fitting coordinates ONLY, never independent checks.
        if "height_validation" in document:
            c.height_validation=document["height_validation"]
            c.qualify_height()
        elif not official:
            raise ValueError("Нужен независимый 3D контроль: метрики без исходных точек недостаточны")
        c.matrix()
        return c

    def matrix(self):
        # Exact value key: in-place edits invalidate validation and the fitted matrix.
        key=json.dumps([self.pixel_points,self.machine_points,self.purpose,self.units,
                        self.distortion_mode,self.acquisition_axes_mm,self.table_z_mm,
                        self.max_error_mm,self.image_size],sort_keys=True,allow_nan=False)
        cached=getattr(self,"_matrix_cache",None)
        if cached is not None and cached[0]==key:return cached[1].copy()
        p = np.asarray(self.pixel_points, np.float64)
        q = np.asarray(self.machine_points, np.float64)
        if self.purpose not in ("physical", "synthetic"):
            raise ValueError("Неизвестный тип калибровки")
        if self.units != "mm" or self.distortion_mode != "rectified_or_negligible":
            raise ValueError("Только мм; требуется заранее исправленная/проверенно малая дисторсия")
        if p.shape != q.shape or p.ndim != 2 or p.shape[1] != 2 or len(p) < 4:
            raise ValueError("Нужно минимум 4 пары точек XY")
        if not np.isfinite(p).all() or not np.isfinite(q).all():
            raise ValueError("Нечисловые точки")
        if len(self.acquisition_axes_mm) != 3 or not np.isfinite(self.acquisition_axes_mm).all():
            raise ValueError("Нужно положение XYZ съёмки")
        if not math.isfinite(self.table_z_mm) or not math.isfinite(self.max_error_mm) or self.max_error_mm <= 0:
            raise ValueError("Некорректная плоскость/допуск")
        if min(self.image_size) <= 0 or len(self.image_size) != 2:
            raise ValueError("Размер изображения")
        for a in (p, q):
            if cv2.contourArea(cv2.convexHull(a.astype(np.float32))) < 1:
                raise ValueError("Вырожденная калибровка")
        width,height=self.image_size
        if np.any(p < 0) or np.any(p > [width,height]):
            raise ValueError("Точки вне кадра")
        h, _ = cv2.findHomography(p, q, 0)
        if h is None or abs(np.linalg.det(h)) < 1e-14 or np.linalg.cond(h) > 1e10:
            raise ValueError("Вырожденная гомография")
        denominators=np.array([[0,0,1],[width,0,1],[width,height,1],[0,height,1]]) @ h[2]
        if not (np.all(denominators > 1e-8) or np.all(denominators < -1e-8)):
            raise ValueError("Горизонт проекции пересекает кадр")
        errors = np.linalg.norm(cv2.perspectiveTransform(p[None], h)[0] - q, axis=1)
        if errors.max() > self.max_error_mm:
            raise ValueError("Ошибка калибровки превышает допуск")
        self._matrix_cache=(key,h.copy())
        return h

    def transform(self, points, inverse=False):
        h = self.matrix()
        height=self.stock_height_mm
        if not math.isfinite(height) or height<0:
            raise ValueError("Высота должна быть конечной и >= 0")
        if self.camera_model:
            K,D,R,t=self.camera_parameters()
            xy=np.asarray(points,float).reshape(-1,2)
            if inverse:
                xyz=np.column_stack([xy,np.full(len(xy),height)])
                return cv2.projectPoints(xyz,cv2.Rodrigues(R)[0],t,K,D)[0].reshape(-1,2)
            rays=np.column_stack([cv2.undistortPoints(xy.reshape(-1,1,2),K,D).reshape(-1,2),np.ones(len(xy))]) @ R
            center=-R.T@t
            if np.any(np.abs(rays[:,2])<1e-10):
                raise ValueError("Луч параллелен плоскости")
            distance=(height-center[2])/rays[:,2]
            if np.any(distance<=0):
                raise ValueError("Плоскость позади камеры")
            return (center+rays*distance[:,None])[:,:2]
        if height!=0:
            raise ValueError("Для ненулевой высоты нужны K/D и поза камеры относительно стола")
        if inverse:
            h = np.linalg.inv(h)
        result = cv2.perspectiveTransform(np.asarray(points, np.float64).reshape(1, -1, 2), h)[0]
        if not np.isfinite(result).all():
            raise ValueError("Точки вне допустимой проекции")
        return result

    def report(self):
        p = cv2.perspectiveTransform(np.asarray(self.pixel_points,float)[None],self.matrix())[0]
        err = np.linalg.norm(p - self.machine_points, axis=1)
        return {"rms_fit_mm": float(np.sqrt(np.mean(err**2))), "max_fit_mm": float(err.max()),
                "note": "Ошибка подгонки, НЕ независимая точность. Проверить отдельными контрольными точками."}

@dataclass
class Profile:
    calibration: Calibration
    params: dict = field(default_factory=dict)
    exclusions_mm: list = field(default_factory=list)
    table_mm: list = field(default_factory=lambda: [0., 0., 200., 150.])
    origin: str = "center"
    flip_180: bool = False
    required_error_mm: float = 2.0
    required_angle_deg: float = 2.0
    clamp: dict = field(default_factory=dict)
    recognition: dict = field(default_factory=dict)
    work_zero_mm: list = field(default_factory=lambda:[0.,0.])
    placement_angles_deg: list = field(default_factory=lambda:[0.,15.,30.,45.,60.,75.,90.,105.,120.,135.,150.,165.,180.,195.,210.,225.,240.,255.,270.,285.,300.,315.,330.,345.])

    nesting: dict = field(default_factory=dict)

    def validate(self):
        if self.nesting:
            from .nesting import settings
            settings(self.nesting)
        if not 1<=len(self.placement_angles_deg)<=73 or not np.isfinite(self.placement_angles_deg).all():
            from PySide6.QtCore import QCoreApplication
            raise ValueError(QCoreApplication.translate("Placement","Разрешённые углы: от 1 до 73 конечных значений"))
        if len(self.work_zero_mm)!=2 or not np.isfinite(self.work_zero_mm).all():
            raise ValueError("Рабочий ноль стола: конечные X/Y, мм")
        self.calibration.matrix()
        c=self.calibration
        if not math.isfinite(c.stock_height_mm) or c.stock_height_mm<0:
            raise ValueError("Некорректная высота заготовки")
        if c.camera_model:c.camera_parameters()
        if c.height_validation:c.qualify_height()
        if not all(math.isfinite(v) and v > 0 for v in (self.required_error_mm, self.required_angle_deg)):
            raise ValueError("Допуски должны быть положительными")
        if self.origin not in ("center", "corner"):
            raise ValueError("Неверный ноль")
        for box in [self.table_mm] + self.exclusions_mm:
            if len(box) != 4 or not np.isfinite(box).all() or box[2] <= box[0] or box[3] <= box[1]:
                raise ValueError("Зоны: [xmin,ymin,xmax,ymax] мм")
        return self

    def to_dict(self):
        return {"schema": 1, **asdict(self)}

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        if d.pop("schema", None) != 1:
            raise ValueError("Неизвестная версия профиля")
        c=dict(d["calibration"])
        if "plane_z_mm" in c:
            if c.get("purpose","physical")!="synthetic":
                raise ValueError("Старый профиль верхней плоскости: повторите калибровку СТОЛА")
            c["table_z_mm"]=c.pop("plane_z_mm")
        d["calibration"] = Calibration(**c)
        return cls(**d).validate()

    def save(self, path):
        self.validate()
        from pathlib import Path
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path):
        from pathlib import Path
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

def demo_profile():
    return Profile(Calibration([[0,0],[800,0],[800,600],[0,600]],
                               [[0,150],[200,150],[200,0],[0,0]], purpose="synthetic"),
                   clamp={"height_known":True,"height_min_mm":0.,"height_max_mm":0.})
