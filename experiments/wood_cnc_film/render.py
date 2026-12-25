"""Film frames from verified source coordinates. Not a mock application UI."""
from __future__ import annotations

import json
import math
import argparse
import re
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .evidence import OUTPUT, ROOT, SOURCE, pose_points, read_paths

SIZE = (1920, 1080)
BG = (13, 23, 31)
FG = (241, 245, 241)
MUTED = (161, 179, 185)
CYAN = (61, 224, 202)
GOLD = (255, 190, 86)
PURPLE = (216, 132, 233)
PANEL = (23, 38, 47)


@lru_cache(maxsize=30)
def font(size, bold=False):
    return ImageFont.truetype("C:/Windows/Fonts/seguisb.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf", size)


def text(draw, xy, value, size=28, fill=FG, bold=False):
    draw.text(xy, str(value), font=font(size, bold), fill=fill)


def wrap(draw, xy, value, width, size=28, fill=FG, spacing=12, bold=False):
    x, y = xy
    line = ""
    for word in value.split():
        candidate = (line+" "+word).strip()
        if draw.textlength(candidate, font=font(size, bold)) > width and line:
            text(draw, (x, y), line, size, fill, bold)
            y += size+spacing
            line = word
        else:
            line = candidate
    text(draw, (x, y), line, size, fill, bold)
    return y+size+spacing


def pill(draw, xy, value, color=CYAN, size=23):
    x, y = xy
    w = draw.textlength(value, font=font(size, True))+32
    draw.rounded_rectangle((x, y, x+w, y+44), radius=12, fill=PANEL, outline=color, width=1)
    text(draw, (x+16, y+5), value, size, color, True)


def speed_badge(image, xy, speed, caption="симуляция"):
    x, y = xy
    overlay = Image.new("RGBA", SIZE)
    draw = ImageDraw.Draw(overlay)
    label = f"×{speed:.1f}   {caption}"
    width = draw.textlength(label, font=font(23, True))+78
    draw.rounded_rectangle((x, y, x+width, y+46), 12, fill=(*BG, 185), outline=(*GOLD, 220), width=1)
    for offset in (0, 15):
        draw.polygon(((x+16+offset,y+13),(x+16+offset,y+33),(x+28+offset,y+23)), fill=(*GOLD,255))
    text(draw, (x+56, y+6), label, 23, (*GOLD,255), True)
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


class Film:
    def __init__(self, locale="ru-RU"):
        if locale not in ("ru-RU", "en-US"):
            raise ValueError(f"Unsupported film locale: {locale}")
        self.locale = locale
        self.output = OUTPUT if locale == "ru-RU" else OUTPUT / locale
        self.script_path = ROOT / "experiments/wood_cnc_film" / ("screenplay.json" if locale == "ru-RU" else "screenplay.en.json")
        self.script = json.loads(self.script_path.read_text(encoding="utf-8"))
        assert self.script["locale"] == locale
        self.labels_path = ROOT / "experiments/wood_cnc_film/labels.en.json"
        self.labels = json.loads(self.labels_path.read_text(encoding="utf-8")) if locale == "en-US" else {}
        if locale == "en-US":
            assert not re.search(r"[А-Яа-яЁё]", json.dumps(self.script, ensure_ascii=False))
            assert not re.search(r"[А-Яа-яЁё]", "".join(self.labels.values()))
        self.geometry = json.loads((SOURCE / "geometry.json").read_text(encoding="utf-8"))
        self.evidence = json.loads((OUTPUT / "verification.json").read_text(encoding="utf-8"))
        assert self.evidence["passed"]
        self.photo = Image.open(SOURCE / "source_pine.jpg").convert("RGB")
        self.small = Image.open(OUTPUT / "photo-640.jpg").convert("RGB")
        self.a = read_paths("trajectories_A.csv")
        self.b = read_paths("trajectories_B_pockets_T2.csv")
        self.width = self.geometry["stock"]["width_mm"]
        self.height = self.geometry["stock"]["height_mm"]
        self.tables = [Image.open(OUTPUT / row["frame"]).convert("RGB") for row in self.evidence["registration"]]
        self.photo_cache = {}

    def tr(self, source, **values):
        # Missing English text is a recording error, never a Russian fallback.
        target = source if self.locale == "ru-RU" else self.labels[source]
        return target.format(**values) if values else target

    def photo_fit(self, rect, low=False):
        key = (tuple(rect), low)
        if key not in self.photo_cache:
            x, y, w, h = rect
            self.photo_cache[key] = (self.small if low else self.photo).resize((w, h), Image.Resampling.LANCZOS)
        return self.photo_cache[key].copy()

    def xy(self, points, rect):
        x, y, w, h = rect
        p = np.asarray(points)
        return np.column_stack((x+p[:, 0]/self.width*w, y+(1-p[:, 1]/self.height)*h))

    def features(self, image, rect, selected=3, label=True):
        overlay = Image.new("RGBA", SIZE)
        d = ImageDraw.Draw(overlay)
        for i, knot in enumerate(self.geometry["knots"]):
            if i >= selected:
                continue
            pts = self.xy(knot["observed_polygon_mm"], rect)
            d.polygon([tuple(p) for p in pts], fill=(*PURPLE, 35), outline=(*PURPLE, 255), width=3)
            if label:
                px, py = self.xy([knot["anchor_mm"]], rect)[0]
                d.rounded_rectangle((px+32, py-63, px+94, py-22), 8, fill=(*BG, 240))
                text(d, (px+42, py-62), knot["id"], 25, PURPLE, True)
        return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    def all_engraving(self, draw, rect, fraction=1, color=CYAN, width=3):
        paths = self.geometry["engrave_paths"]
        count = fraction*len(paths)
        for i, path in enumerate(paths):
            n = min(len(path["xy_mm"]), math.ceil(max(0, count-i)*len(path["xy_mm"])))
            if n >= 2:
                xy = self.xy(path["xy_mm"][:n], rect)
                draw.line([tuple(p) for p in xy], fill=color, width=width, joint="curve")

    def cuts(self, image, rect, data, progress, diameter):
        elapsed = data["time"][-1]*np.clip(progress, 0, 1)
        end = min(len(data["points"])-1, max(1, int(np.searchsorted(data["time"], elapsed))))
        xyz = data["points"]
        fraction = np.clip((elapsed-data["time"][end-1])/max(1e-9, data["time"][end]-data["time"][end-1]), 0, 1)
        position = xyz[end-1] + (xyz[end]-xyz[end-1])*fraction
        local = xyz[:end+1].copy()
        local[-1] = position
        xy = self.xy(local, rect)
        pixels = np.rint(xy).astype(np.int32)
        draw_buffer = np.asarray(image).copy()
        active = (~data["rapid"][:end+1]) & (local[:, 2] < 0)
        transitions = np.flatnonzero(np.diff(np.r_[False, active, False]))
        for start, stop in zip(transitions[::2], transitions[1::2]):
            contour = pixels[max(0, start-1):stop]
            if len(contour) < 2:
                continue
            tool_width = max(3, round(diameter*rect[2]/self.width))
            cv2.polylines(draw_buffer, [contour], False, (59, 43, 29), tool_width+2, cv2.LINE_AA)
            cv2.polylines(draw_buffer, [contour], False, CYAN if diameter == 2 else GOLD, 2, cv2.LINE_AA)
        image = Image.fromarray(draw_buffer)
        d = ImageDraw.Draw(image)
        px, py = xy[-1]
        radius = max(8, diameter*rect[2]/self.width/2)
        d.ellipse((px-radius, py-radius, px+radius, py+radius), outline=GOLD, width=3)
        d.line((px-21, py, px+21, py), fill=FG, width=1)
        d.line((px, py-21, px, py+21), fill=FG, width=1)
        return image, position, elapsed

    def table(self, image, rect, case, progress=1, features=False):
        x, y, w, h = rect
        image.paste(self.tables[case].resize((w, h), Image.Resampling.LANCZOS), (x, y))
        d = ImageDraw.Draw(image)
        row = self.evidence["registration"][case]
        def project(points):
            p = pose_points(points, row["detected_pose"])
            return np.column_stack((x+p[:, 0]/800*w, y+(1-p[:, 1]/500)*h))
        if features:
            n = min(len(row["target_inliers_px"]), max(1, int(progress*len(row["target_inliers_px"]))))
            for px, py in row["target_inliers_px"][:n]:
                px, py = x+px/1600*w, y+py/1000*h
                d.ellipse((px-5, py-5, px+5, py+5), fill=CYAN, outline=BG, width=1)
        if progress > .35:
            corners = project([[0,0],[self.width,0],[self.width,self.height],[0,self.height],[0,0]])
            d.line([tuple(p) for p in corners], fill=CYAN, width=2)
        if progress > .55:
            fraction = min(1, (progress-.55)/.35)
            for path in self.geometry["engrave_paths"][:math.ceil(fraction*31)]:
                points = project(path["xy_mm"])
                d.line([tuple(p) for p in points], fill=CYAN, width=max(2, round(w/500)), joint="curve")
        return image

    def frame(self, scene_index, progress, duration=20):
        p = float(np.clip(progress, 0, 1))
        scene = self.script["scenes"][scene_index]
        image = Image.new("RGB", SIZE, BG)
        d = ImageDraw.Draw(image)
        text(d, (60, 30), self.tr("SCREPH   /   ФОТО → ИДЕЯ → ТРАЕКТОРИИ"), 23, CYAN, True)
        text(d, (60, 78), scene["title"], 48, FG, True)
        text(d, (60, 147), scene["label"], 26, MUTED)
        rect = (60, 240, 1260, 710)
        sx = 1390
        if scene_index in (0, 2, 3, 4):
            image.paste(self.photo_fit(rect), rect[:2])
            if scene_index == 0:
                image = self.features(image, rect, min(3, 1+int(p*3)))
                d = ImageDraw.Draw(image)
                text(d, (sx, 243), self.tr("ОСОБЕННОСТИ"), 23, MUTED, True)
                for i, (a, b) in enumerate((("01", self.tr("Сучки")), ("02", self.tr("Волокна")), ("03", self.tr("Цвет древесины")))):
                    text(d, (sx, 310+i*105), a, 30, CYAN if p >= i/3 else MUTED, True)
                    text(d, (sx+65, 310+i*105), b, 29)
                # Detail corresponds to the knot currently being discussed.
                index = min(2, int(p*3))
                anchor = np.array(self.geometry["knots"][index]["anchor_mm"])
                cx, cy = anchor[0]/self.width*self.photo.width, (1-anchor[1]/self.height)*self.photo.height
                crop = self.photo.crop((int(cx-480), int(cy-290), int(cx+480), int(cy+290)))
                image.paste(crop.resize((450, 272)), (sx, 650))
                text(ImageDraw.Draw(image), (sx, 932), self.tr("Фото: Eleonora Vokueva / Pexels"), 18, MUTED)
            elif scene_index == 2:
                image = self.features(image, rect)
                d = ImageDraw.Draw(image)
                self.all_engraving(d, rect, min(1, p*1.3), width=4)
                pill(d, (sx, 240), self.tr("«Луна над прудом»"))
                for i, label in enumerate((self.tr("K1 → луна"), self.tr("K2, K3 → кувшинки"), self.tr("Волокна → линии воды"))):
                    wrap(d, (sx, 340+i*100), label, 455, 31, CYAN if p > i*.25 else MUTED)
                wrap(d, (sx, 680), self.tr("Два варианта · CSV · G-code"), 440, 29, FG, bold=True)
                wrap(d, (sx, 790), self.tr("Границы сучков заданы контурами. Масштаб примера: 300 мм."), 450, 25, MUTED)
            elif scene_index in (3, 4):
                if scene_index == 3:
                    image = self.features(image, rect)
                else:
                    self.all_engraving(ImageDraw.Draw(image), rect, width=3)
                data = self.a if scene_index == 3 else self.b
                image, pos, elapsed = self.cuts(image, rect, data, p, 2 if scene_index == 3 else 3)
                speed = data["time"][-1]/duration
                image = speed_badge(image, (86, 263), speed, self.tr("симуляция"))
                d = ImageDraw.Draw(image)
                text(d, (sx, 246), self.tr("ТЕКУЩАЯ ПОЗИЦИЯ"), 23, MUTED, True)
                for i, axis in enumerate("XYZ"):
                    text(d, (sx, 310+i*70), self.tr("{axis}   {position:8.2f} мм", axis=axis, position=pos[i]), 36, CYAN, True)
                text(d, (sx, 555), self.tr("{percent:.0f}% траектории", percent=p*100), 33, FG, True)
                d.rounded_rectangle((sx, 612, 1845, 625), 6, fill=PANEL)
                d.rounded_rectangle((sx, 612, sx+max(12,455*p), 625), 6, fill=CYAN)
                if scene_index == 3:
                    wrap(d, (sx, 690), self.tr("Сучки сохраняются внутри композиции"), 450, 31, PURPLE, bold=True)
                    wrap(d, (sx, 825), self.tr("Показан след инструмента с учётом диаметра."), 450, 26, MUTED)
                else:
                    wrap(d, (sx, 690), self.tr("Выборка по слоям · шаг 1 мм"), 450, 31, GOLD, bold=True)
                    d.rectangle((sx, 810, sx+420, 882), fill=(159, 119, 76))
                    depth = min(12, max(0, -pos[2]))/12*72
                    d.rectangle((sx+150, 810, sx+260, 810+depth), fill=BG)
                    text(d, (sx, 895), self.tr("Схема сечения · толщина 12 мм"), 22, MUTED)
        elif scene_index == 1:
            for idx, (box, low) in enumerate((((60, 300, 870, 490), False), ((990, 300, 870, 490), True))):
                image.paste(self.photo_fit(box, low), box[:2])
                image = self.features(image, box, min(3, int(p*4)+1))
                d = ImageDraw.Draw(image)
                text(d, (box[0], 235), self.tr("Исходная фотография") if not low else self.tr("640 × 360 · JPEG 25%"), 33, FG, True)
            d = ImageDraw.Draw(image)
            wrap(d, (60, 850), self.tr("Небольшое фото: обсуждение идеи и композиции"), 870, 30, CYAN)
            wrap(d, (990, 850), self.tr("Размеры и границы дефектов: отдельная проверка перед обработкой"), 870, 30, GOLD)
        elif scene_index == 5:
            self.table(image, (60, 230, 1260, 787), 0, p, features=True)
            d = ImageDraw.Draw(image)
            labels = [self.tr("Фото на столе"), self.tr("Сопоставление текстуры"), self.tr("Поворот и смещение"), self.tr("Наложение траекторий")]
            for i, label in enumerate(labels):
                col = CYAN if p >= i*.23 else MUTED
                text(d, (sx, 260+i*100), f"0{i+1}", 26, col, True)
                wrap(d, (sx+60, 260+i*100), label, 390, 29, col)
            actual = self.evidence["registration"][0]["detected_pose"]
            if p > .4:
                wrap(d, (sx, 740), self.tr("Поворот {angle:.1f}°\nX {x:.1f} · Y {y:.1f} мм", **actual), 455, 31, FG, bold=True)
            wrap(d, (sx, 895), self.tr("На станке: калибровка камеры относительно стола"), 455, 25, GOLD)
        elif scene_index == 6:
            for i in range(3):
                x = 60+i*620
                self.table(image, (x, 345, 580, 363), i, min(1, .65+max(0,p-i*.17)*1.7))
                d = ImageDraw.Draw(image)
                row = self.evidence["registration"][i]
                text(d, (x, 265), self.tr("Положение {number}  ·  {angle:+.1f}°", number=i+1, angle=row['detected_pose']['angle']), 32, CYAN, True)
                text(d, (x, 740), self.tr("{inliers} совпадений текстуры", inliers=row['inliers']), 27, FG)
                text(d, (x, 785), self.tr("Масштаб траекторий сохранён"), 25, MUTED)
            d = ImageDraw.Draw(image)
            wrap(d, (60, 900), self.tr("Три независимые проверки на модели кадра. Точность реальной системы измеряют отдельно."), 1770, 29, GOLD)
        elif scene_index == 7:
            for row, labels in enumerate(((self.tr("Фото заготовки"), self.tr("Агент → рисунок"), self.tr("Заготовка на столе"), self.tr("Привязка")),
                                           (self.tr("Заготовка на столе"), self.tr("Фото → агент"), self.tr("Рисунок по дефектам"), self.tr("Привязка")))):
                y = 355+row*335
                text(d, (60, y-85), self.tr("1. Подготовить заранее") if row == 0 else self.tr("2. Подготовить после закрепления"), 35, FG, True)
                for i, label in enumerate(labels):
                    x = 60+i*465
                    active = int(p*8) >= row*4+i
                    d.rounded_rectangle((x, y, x+400, y+145), 18, fill=PANEL, outline=CYAN if active else (57,71,79), width=3)
                    wrap(d, (x+28, y+38), label, 350, 29, CYAN if active else MUTED, bold=True)
                    if i < 3:
                        text(d, (x+419, y+43), "→", 38, CYAN if active else MUTED)
            text(d, (60, 947), self.tr("Для второго варианта нужно проверить время генерации на выбранной модели."), 28, GOLD)
        elif scene_index == 8:
            self.table(image, (60, 240, 1260, 787), 0, 1)
            d = ImageDraw.Draw(image)
            text(d, (sx, 240), self.tr("ОПЕРАТОР ПРОВЕРЯЕТ"), 24, MUTED, True)
            for i, label in enumerate((self.tr("Рисунок и дефекты"), self.tr("Крепления и отступы"), self.tr("Фрезу и глубину"), self.tr("Передачу на станок"))):
                col = CYAN if p >= i*.18 else MUTED
                d.ellipse((sx, 321+i*84, sx+14, 335+i*84), fill=col)
                wrap(d, (sx+32, 306+i*84), label, 425, 29, col)
            pill(d, (sx, 723), self.tr("Подтвердить результат"), GOLD, 27)
            text(d, (sx, 840), "screph.com", 46, FG, True)
            wrap(d, (sx, 913), self.tr("Компьютерное зрение + агентная разработка"), 450, 25, MUTED)
        d = ImageDraw.Draw(image)
        # Same invariant in every frame: explanatory visualization, no physical run.
        d.rectangle((0, 1025, 1920, 1080), fill=BG)
        text(d, (60, 1038), self.tr("Визуализация рассчитанных данных · физическая обработка не выполнялась"), 20, MUTED)
        text(d, (1745, 1038), f"{scene_index+1:02d} / 09", 22, FG, True)
        d.rectangle((0, 1074, int(1920*(scene_index+p)/9), 1080), fill=CYAN)
        return image


def preview(locale="ru-RU"):
    film = Film(locale)
    directory = film.output / "storyboard"
    directory.mkdir(parents=True, exist_ok=True)
    thumbs = Image.new("RGB", (1440, 810), BG)
    for i, scene in enumerate(film.script["scenes"]):
        frame = film.frame(i, .78)
        frame.save(directory / f"{i+1:02d}-{scene['id']}.jpg", quality=94)
        thumbs.paste(frame.resize((480, 270)), ((i%3)*480, (i//3)*270))
    thumbs.save(film.output / "storyboard.jpg", quality=95)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--locale", choices=("ru-RU", "en-US"), default="ru-RU")
    preview(parser.parse_args().locale)
