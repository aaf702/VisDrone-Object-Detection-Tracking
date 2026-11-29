"""Run the VisDrone target follower against a local Tello flight model."""

import argparse
import csv
from dataclasses import dataclass
from itertools import count, islice
from math import isfinite, sin
from pathlib import Path
from threading import Condition, Event, Thread
from time import monotonic

from z_ibvs import ibvs


ROOT = Path(__file__).resolve().parent
HOVER = (0, 0, 0, 0)
SCENE_DEPTH = 4.0
WINDOW = "VisDrone Tello Emulator"
LIVE_FRAME_TIMEOUT = 2.0


@dataclass(frozen=True)
class Track:
    id: int
    label: str
    confidence: float
    box: tuple[float, float, float, float]


class TargetLock:
    def __init__(self, target_class, target_id):
        self.label = target_class.casefold() if target_class else None
        self.id = target_id

    def select(self, tracks):
        candidates = [track for track in tracks
                      if self.label is None or track.label.casefold() == self.label]
        if self.id is None and candidates:
            self.id = max(candidates, key=lambda track: track.confidence).id
        return next((track for track in candidates if track.id == self.id), None)


def follow(track, width, height):
    if track is None:
        return HOVER
    x1, y1, x2, y2 = track.box
    if not all(map(isfinite, track.box)) or x2 <= x1 or y2 <= y1:
        return HOVER
    motion = ibvs(track.box, width, height)
    # z_ibvs.r is negative for a box right of center. Tello right is positive.
    # Increase the forward response to compensate for the smaller width error.
    return tuple(max(-50, min(50, round(value))) for value in (
        -100 * motion["r"], 300 * motion["f"], 100 * motion["u"], 0,
    ))


@dataclass
class TelloEmulator:
    right: float = 0.0
    forward: float = 0.0
    altitude: float = 0.0
    airborne: bool = False

    def takeoff(self):
        self.altitude = 1.0
        self.airborne = True

    def land(self):
        self.altitude = 0.0
        self.airborne = False

    def step(self, rc, dt):
        if self.airborne:
            right, forward, up, _yaw = rc
            # Approximate velocity in m/s, with fixed heading and bounded travel.
            self.right = max(-6.0, min(6.0, self.right + right * 0.02 * dt))
            self.forward = max(-4.0, min(3.6, self.forward + forward * 0.02 * dt))
            self.altitude = max(0.2, min(5.0, self.altitude + up * 0.02 * dt))

    def camera_transform(self, width, height):
        depth = SCENE_DEPTH - self.forward
        scale = SCENE_DEPTH / depth
        focal = 0.8 * width
        return (scale,
                (1 - scale) * width / 2 - focal * self.right / depth,
                (1 - scale) * height / 2 + focal * (self.altitude - 1) / depth)


class LiveCapture:
    """Keep only the newest frame while the inference loop is busy."""

    def __init__(self, capture):
        self.capture = capture
        self.ready = Condition()
        self.stop = Event()
        self.latest = None
        self.finished = False
        self.thread = Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while not self.stop.is_set():
                ok, frame = self.capture.read()
                if not ok:
                    break
                with self.ready:
                    self.latest = monotonic(), frame
                    self.ready.notify()
        finally:
            with self.ready:
                self.finished = True
                self.ready.notify()
            self.capture.release()

    def next_frame(self):
        with self.ready:
            self.ready.wait_for(lambda: self.latest is not None or self.finished, LIVE_FRAME_TIMEOUT)
            item = self.latest
            self.latest = None
            return item

    def close(self):
        self.stop.set()
        self.thread.join(timeout=LIVE_FRAME_TIMEOUT)


def synthetic_frame(index, drone, width, height):
    scale, tx, ty = drone.camera_transform(width, height)
    # Two nearby IDs and a short occlusion exercise target lock and hover.
    targets = [(1, 0.69 + 0.10 * sin(index / 35), 0.36, 0.10),
               (2, 0.24, 0.60, 0.09)]
    tracks = []
    for target_id, x, y, size in targets:
        if target_id == 1 and 80 <= index < 100:
            continue
        cx, cy = scale * x * width + tx, scale * y * height + ty
        half_width, half_height = scale * size * width / 2, scale * size * width / 4
        if 0 <= cx < width and 0 <= cy < height:
            tracks.append(Track(target_id, "Car", 0.98 if target_id == 1 else 0.85,
                                (cx - half_width, cy - half_height,
                                 cx + half_width, cy + half_height)))
    return tracks


def tracked_boxes(model, frame, class_id, device):
    result = model.track(frame, tracker=str(ROOT / "bytetrack_custom.yaml"),
                         imgsz=960, conf=0.05, iou=0.5, max_det=300,
                         classes=class_id, device=device, persist=True, verbose=False)[0]
    boxes = result.boxes
    if boxes is None or boxes.id is None:
        return []
    boxes = boxes.cpu()
    return [Track(int(track_id), result.names[int(label)], float(score), tuple(box))
            for track_id, label, score, box in zip(boxes.id.tolist(), boxes.cls.tolist(),
                                                  boxes.conf.tolist(), boxes.xyxy.tolist())]


def annotate(cv2, frame, tracks, target, status, rc, drone):
    height, width = frame.shape[:2]
    cv2.drawMarker(frame, (width // 2, height // 2), (255, 235, 150),
                   cv2.MARKER_CROSS, 24, 2)
    for track in tracks:
        x1, y1, x2, y2 = map(round, track.box)
        active = track == target
        color = (114, 239, 106) if active else (170, 170, 170)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 3 if active else 1)
        cv2.putText(frame, f"{track.label} #{track.id}", (x1, max(16, y1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1, cv2.LINE_AA)
    cv2.rectangle(frame, (0, 0), (width, 76), (25, 22, 18), -1)
    lock = f"  #{target.id} {target.label}" if target else ""
    lines = (f"TELLO EMULATOR  |  {status}{lock}",
             f"RC [right, forward, up, yaw]  {'  '.join(map(str, rc))}",
             f"Right {drone.right:+.2f} m    Forward {drone.forward:+.2f} m    Alt {drone.altitude:.2f} m")
    for y, line in zip((21, 44, 65), lines):
        cv2.putText(frame, line, (12, y), cv2.FONT_HERSHEY_SIMPLEX, 0.52,
                    (224, 241, 244), 1, cv2.LINE_AA)


def run(args, parser):
    is_live = args.camera is not None or args.stream is not None
    uses_model = is_live or args.scene is not None or args.video is not None
    needs_image = uses_model or not args.headless or args.output is not None
    if needs_image:
        try:
            import cv2
            import numpy as np
        except ImportError:
            parser.error("install requirements-tello.txt or run the headless synthetic demo")
    model = capture = live = scene = writer = None
    window_open = False
    dt = 0.1
    width, height = 960, 540
    drone = TelloEmulator()
    lock = TargetLock(args.target_class, args.target_id)
    frames = tracked = 0

    try:
        if args.scene is not None:
            scene = cv2.imread(str(args.scene))
            if scene is None:
                parser.error(f"cannot read scene image {args.scene}")
            source_height, source_width = scene.shape[:2]
            height = max(2, round(width * source_height / source_width / 2) * 2)
            scene = cv2.resize(scene, (width, height), interpolation=cv2.INTER_AREA)
        elif args.video is not None:
            capture = cv2.VideoCapture(str(args.video))
            if not capture.isOpened():
                parser.error(f"cannot open video {args.video}")
            fps = capture.get(cv2.CAP_PROP_FPS)
            if isfinite(fps) and fps > 0:
                dt = 1 / fps

        class_id = None
        if uses_model:
            try:
                from ultralytics import YOLO
            except ImportError:
                parser.error("install requirements-tello.txt to use the VisDrone model")
            if not args.weights.is_file():
                parser.error(f"cannot find weights {args.weights}")
            model = YOLO(str(args.weights))
            if lock.label is not None:
                class_id = next((index for index, label in model.names.items()
                                 if label.casefold() == lock.label), None)
                if class_id is None:
                    parser.error(f"unknown class {args.target_class}; available: {', '.join(model.names.values())}")

        if is_live:
            if args.camera is not None:
                capture = cv2.VideoCapture(args.camera)
            else:
                capture = cv2.VideoCapture(args.stream, cv2.CAP_FFMPEG, [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC, 2000,
                ])
            if not capture.isOpened():
                parser.error("cannot open live video source")
            fps = capture.get(cv2.CAP_PROP_FPS)
            if isfinite(fps) and fps > 0:
                dt = 1 / fps
            live = LiveCapture(capture)

        with args.log.open("w", encoding="utf-8", newline="") as logfile:
            log = csv.writer(logfile)
            log.writerow(("frame", "time_s", "status", "locked_id", "confidence", "frame_width", "frame_height",
                          "x1", "y1", "x2", "y2", "rc_right", "rc_forward", "rc_up", "rc_yaw",
                          "right_m", "forward_m", "altitude_m"))
            drone.takeoff()
            limit = args.frames if args.frames is not None else (None if capture is not None else 250)
            started = monotonic()
            last_control = started
            for index in islice(count(), limit):
                captured_at = None
                if live is not None:
                    item = live.next_frame()
                    if item is None:
                        if index == 0:
                            parser.error("no frames received from the live video source")
                        print("Live video stopped delivering frames. Ending simulated flight.")
                        break
                    captured_at, frame = item
                    height, width = frame.shape[:2]
                elif capture is not None:
                    ok, frame = capture.read()
                    if not ok:
                        if index == 0:
                            parser.error(f"no decodable frames in {args.video}")
                        break
                    height, width = frame.shape[:2]
                elif scene is not None:
                    frame = scene
                elif needs_image:
                    frame = np.full((height, width, 3), (45, 39, 28), dtype=np.uint8)

                if scene is not None or args.virtual_camera:
                    scale, tx, ty = drone.camera_transform(width, height)
                    matrix = np.array([[scale, 0, tx], [0, scale, ty]], dtype=np.float32)
                    frame = cv2.warpAffine(frame, matrix, (width, height), borderValue=(34, 32, 26))
                tracks = (tracked_boxes(model, frame, class_id, args.device) if model is not None
                          else synthetic_frame(index, drone, width, height))
                now = monotonic()
                fresh = captured_at is None or now - captured_at <= LIVE_FRAME_TIMEOUT
                target = lock.select(tracks) if fresh else None
                rc = follow(target, width, height)
                status = "HOVER / SEARCHING" if lock.id is None else "HOVER / LOST"
                if target is not None:
                    status = "FOLLOWING"
                elif not fresh:
                    status = "HOVER / STALE VIDEO"
                elapsed = now - started if is_live else index * dt
                log.writerow((index, round(elapsed, 4), status, lock.id,
                              target.confidence if target else None, width, height,
                              *(target.box if target else (None,) * 4), *rc,
                              round(drone.right, 4), round(drone.forward, 4), round(drone.altitude, 4)))
                frames += 1
                tracked += target is not None
                if not args.headless or args.output is not None:
                    annotate(cv2, frame, tracks, target, status, rc, drone)
                    if args.output is not None:
                        if writer is None:
                            writer = cv2.VideoWriter(str(args.output), cv2.VideoWriter_fourcc(*"mp4v"),
                                                     1 / dt, (width, height))
                            if not writer.isOpened():
                                parser.error(f"cannot write MP4 {args.output}")
                        writer.write(frame)
                    if not args.headless:
                        if not window_open:
                            cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
                            scale = min(1, 1000 / width, 750 / height)
                            cv2.resizeWindow(WINDOW, round(width * scale), round(height * scale))
                            window_open = True
                        cv2.imshow(WINDOW, frame)
                        key = cv2.waitKey(1 if is_live else max(1, round(1000 * dt))) & 0xFF
                        if key in (ord("q"), 27):
                            break
                        try:
                            visible = cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE)
                        except cv2.error:
                            visible = -1
                        if visible < 1:
                            break
                drone.step(rc, min(now - last_control, 0.25) if is_live else dt)
                last_control = now
    except KeyboardInterrupt:
        pass
    finally:
        drone.land()
        if live is not None:
            live.close()
        elif capture is not None:
            capture.release()
        if writer is not None:
            writer.release()
        if window_open:
            cv2.destroyAllWindows()

    print(f"Processed {frames} frames, followed the target on {tracked}. Telemetry: {args.log}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--scene", type=Path, help="image for closed-loop model inference")
    source.add_argument("--video", type=Path, help="recorded video for model and command replay")
    source.add_argument("--camera", type=int, help="live webcam index, usually 0")
    source.add_argument("--stream", help="live video URL, for example RTSP or HTTP MJPEG")
    parser.add_argument("--virtual-camera", action="store_true",
                        help="apply simulated movement to the live view before tracking")
    parser.add_argument("--weights", type=Path, default=ROOT / "best.pt")
    parser.add_argument("--device", help="Ultralytics device, for example cpu or 0")
    parser.add_argument("--target-class", help="class name, for example Car")
    parser.add_argument("--target-id", type=int, help="lock to a specific ByteTrack ID")
    parser.add_argument("--headless", action="store_true", help="skip the OpenCV window")
    parser.add_argument("--frames", type=int, help="maximum number of frames")
    parser.add_argument("--log", type=Path, default=Path("tello_telemetry.csv"))
    parser.add_argument("--output", type=Path, help="save annotated frames to an MP4 file")
    args = parser.parse_args()
    if args.frames is not None and args.frames < 1:
        parser.error("--frames must be positive")
    if args.camera is not None and args.camera < 0:
        parser.error("--camera cannot be negative")
    if args.virtual_camera and args.camera is None and args.stream is None:
        parser.error("--virtual-camera requires --camera or --stream")
    if args.target_id is not None and args.target_id < 1:
        parser.error("--target-id must be positive")
    if args.output is not None and args.output.suffix.lower() != ".mp4":
        parser.error("--output must end in .mp4")
    paths = [args.log.resolve()]
    if args.output is not None:
        paths.append(args.output.resolve())
    inputs = {path.resolve() for path in (args.scene, args.video, args.weights) if path is not None}
    if len(set(paths)) != len(paths) or inputs.intersection(paths):
        parser.error("telemetry and video outputs must use distinct paths away from input files")
    try:
        run(args, parser)
    except OSError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
