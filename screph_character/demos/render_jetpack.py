"""Continuous 30fps component render of actual flight and CRT state owners."""
from __future__ import annotations
import hashlib
import json
import os
from dataclasses import asdict
from screph_character.paths import ARTIFACTS_ROOT, NARRATION_ROOT
import subprocess

os.environ['QT_QPA_PLATFORM'] = 'windows'
import imageio_ffmpeg
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget
from screph_character.demos.preview import configure_preview
from screph_character.robot_actor import RobotActor

FPS = 30
WIDTH, HEIGHT = 1280, 800
DURATION = 24
TIMELINE = [
    (0, 'off', 'Белая вспышка разворачивается в экран'),
    (90, 'ascent-right', 'Подъём · разгон и торможение реактивной тягой'),
    (231, 'descent-right', 'Спуск · тяга усиливается перед остановкой'),
    (372, 'ascent-left', 'Зеркальный профиль · повторный подъём'),
    (513, 'descent-left', 'Корпус влево · голова смотрит на зрителя'),
    (660, 'front', 'Анфас · экран плавно гаснет до белой точки'),
]
PHASE_RU = {'ignite': 'Зажигание', 'accelerate': 'Разгон', 'cruise': 'Равномерный полёт',
            'brake': 'Торможение', 'settle': 'Остановка', 'hover': 'Зависание'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(actor, index, scene):
    frame = actor.motion_frame
    return {'frame': index, 'time': round((index+1)/FPS, 6), 'scene': scene,
            'action': frame.action, 'progress': frame.progress,
            'feet': [frame.position.x, frame.position.y],
            'velocity': [frame.velocity.x, frame.velocity.y],
            'acceleration': [frame.acceleration.x, frame.acceleration.y],
            'airborne': frame.airborne, 'thrust': actor.robot.thrust, 'motion_thrust': frame.thrust, 'flight_phase': frame.flight_phase,
            'body_yaw': actor.robot.body_yaw, 'head_yaw': actor.robot.head_yaw,
            'angles': dict(actor.robot.angles), 'power_state': actor.power.state,
            'powered': actor.power.powered, 'power_busy': actor.power.busy,
            'power_frame': asdict(actor.power.frame)}


def sample_key(state, captured):
    p = state['power_frame']
    if state['power_state'] == 'starting':
        if p['flare_width'] < 8 and p['flare_opacity'] > .6:
            return 'power-on-dot-star'
        if 65 < p['flare_width'] < 96 and p['flare_height'] < 6:
            return 'power-on-white-stripe'
        if p['flare_height'] > 55 and p['face_opacity'] < .01:
            return 'power-on-expanded-screen'
    if state['scene'] == 'off' and state['powered']:
        return 'power-on-face'
    if state['power_state'] == 'stopping':
        if p['face_opacity'] > .05 and p['shell_opacity'] < .75:
            return 'power-off-dim'
        if 10 < p['flare_width'] < 40 and p['flare_spike'] > .75:
            return 'power-off-flare'
        if p['flare_width'] > 80 and p['flare_height'] < 5:
            return 'power-off-thick-center-stripe'
        if p['flare_width'] < 7 and p['flare_opacity'] > .65:
            return 'power-off-dot'
    if state['scene'] == 'front' and state['power_state'] == 'off':
        return 'power-off-invisible'
    phase = state['flight_phase']
    if state['airborne'] and phase in ('accelerate', 'brake') and abs(state['acceleration'][1]) > 70:
        return state['scene'] + '-' + phase
    if state['scene'] == 'descent-left' and phase == 'cruise' and abs(state['head_yaw']) < .02:
        return 'independent-head-mirrored-flight'
    return None


def main():
    root = ARTIFACTS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    configure_preview(app)
    host = QWidget()
    host.resize(850, 620)
    host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    host.setAutoFillBackground(True)
    actor = RobotActor(host, base_scale=3.0, powered=False)
    actor.timer.stop()
    host.show(); actor.show(); app.processEvents()
    actor.place(QPointF(400, 460))
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output = root / 'robot-jetpack-crt.mp4'
    staging = root / 'jetpack-writing.mp4'
    command = [ffmpeg, '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'rgb24',
               '-video_size', f'{WIDTH}x{HEIGHT}', '-framerate', str(FPS), '-i', 'pipe:0', '-an',
               '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-pix_fmt', 'yuv420p',
               '-movflags', '+faststart', str(staging)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    samples, states, captured, scene, label = [], [], set(), 'off', TIMELINE[0][2]
    captions = [{'first_frame': start, 'scene': key, 'display_text': text, 'speech_text': text}
                for start, key, text in TIMELINE]
    cropping = []
    try:
        for index in range(DURATION*FPS):
            if index == 15:
                actor.set_power(True)
            for start, key, text in TIMELINE:
                if index == start:
                    scene, label = key, text
            if index == 90:
                actor.set_facing('right')
                actor.walk_feet_to(QPointF(425, 310), speed=110)
            elif index == 231:
                actor.walk_feet_to(QPointF(450, 560), speed=110)
            elif index == 372:
                actor.set_facing('left')
                actor.walk_feet_to(QPointF(425, 310), speed=110)
            elif index == 513:
                actor.set_facing('shoulder')
                actor.walk_feet_to(QPointF(400, 560), speed=110)
            elif index == 660:
                actor.set_facing('front')
            elif index == 681:
                actor.set_power(False)
            actor.advance_frame(1/FPS)
            state = record(actor, index, scene)
            states.append(state)
            bound = actor.robot.sceneBoundingRect()
            if not QRectF(actor.viewport().rect()).contains(bound):
                cropping.append(index)
            canvas = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB888)
            canvas.fill(QColor('#17232e'))
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor('#aeb3b7')); painter.setFont(QFont('Segoe UI', 11))
            painter.drawText(28, 30, 'SCREPH / РЕАКТИВНЫЙ РАНЕЦ И ЭЛТ-ЭКРАН')
            painter.setPen(QColor('#edf3f6')); painter.setFont(QFont('Segoe UI', 20, QFont.Weight.DemiBold))
            painter.drawText(QRectF(28, 45, WIDTH-56, 57), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            host.render(painter, QPoint(20, 110))
            painter.setPen(QColor('#aeb3b7')); painter.setFont(QFont('Segoe UI', 12))
            painter.drawText(906, 175, 'Экран крупным планом')
            actor.stage.render(painter, QRectF(900, 205, 340, 245),
                               QRectF(actor.robot.x()-82, actor.robot.y()-135, 164, 118),
                               Qt.AspectRatioMode.KeepAspectRatio)
            painter.setPen(QColor('#70d7c1')); painter.setFont(QFont('Segoe UI', 15, QFont.Weight.DemiBold))
            painter.drawText(906, 515, ('Экран' if actor.power.busy else 'Выключен') if not actor.power.powered else PHASE_RU.get(state['flight_phase'], 'Покой'))
            painter.setPen(QColor('#c5d0d8')); painter.setFont(QFont('Consolas', 12))
            painter.drawText(906, 551, f"Vy {state['velocity'][1]:+6.1f}")
            painter.drawText(906, 581, f"Ay {state['acceleration'][1]:+6.1f}")
            painter.drawText(906, 611, f"Тяга {state['thrust']:.2f}")
            painter.setPen(QColor('#9fb1bf')); painter.setFont(QFont('Segoe UI', 11))
            painter.drawText(28, 769, 'Непрерывная запись компонента · 30 кадров/с · крупный план ×3 · размер в площадке ×⅓')
            painter.end()
            key = sample_key(state, captured)
            if key and key not in captured:
                path = root / ('jetpack-'+key+'.png')
                if not canvas.save(str(path)):
                    raise RuntimeError('PNG save failed: '+str(path))
                samples.append(dict(state, image=str(path), sha256=digest(path)))
                captured.add(key)
            process.stdin.write(bytes(canvas.constBits()))
        process.stdin.close()
        errors = process.stderr.read().decode('utf-8', errors='replace')
        if process.wait(timeout=60):
            raise RuntimeError(errors)
    finally:
        if process.poll() is None:
            process.kill(); process.wait()
        actor.stop(); host.close(); app.processEvents(); app.quit()
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(staging), '-f', 'null', '-'],
                   check=True, capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    required = {'power-on-dot-star', 'power-on-white-stripe', 'power-on-expanded-screen', 'power-on-face',
                'power-off-thick-center-stripe', 'power-off-dot', 'power-off-invisible',
                'ascent-right-accelerate', 'ascent-right-brake', 'descent-right-accelerate', 'descent-right-brake',
                'ascent-left-accelerate', 'ascent-left-brake', 'descent-left-accelerate', 'descent-left-brake',
                'independent-head-mirrored-flight'}
    missing = sorted(required-captured)
    if cropping or missing:
        raise RuntimeError(f'Incomplete preview: cropped frames={cropping}, missing samples={missing}')
    staging.replace(output)
    report = {'kind': 'deterministic Qt component render', 'status': 'passed', 'video': str(output),
              'fps': FPS, 'frame_count': len(states), 'duration': DURATION, 'width': WIDTH, 'height': HEIGHT,
              'audio': False, 'captions': captions, 'samples': samples, 'telemetry': states,
              'size_factor': RobotActor.SIZE_FACTOR, 'actual_playground_scale_preserved': True,
              'explicit_video_enlargement': 3, 'video_actor_scale': 1.0, 'video_decoded': True,
              'cropped_frames': cropping, 'sha256': digest(output),
              'method': 'RobotActor.advance_frame(1/30), actual MotionEngine and ScreenPower; no pose overrides'}
    (root/'jetpack-preview-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('samples', 'telemetry', 'captions')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
