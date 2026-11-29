# VisDrone Object Detection, Tracking and IBVS

## Project Overview

This project explores three computer vision and control techniques for drone applications using the VisDrone2019 dataset:

1. **YOLO11s:** Object detection in aerial images and videos.
2. **ByteTrack:** Multi-object tracking across consecutive video frames.
3. **IBVS:** Image-based visual servoing for calculating target-following motion commands.

## 1. YOLO11s – Object Detection

YOLO11s is trained on the VisDrone2019 dataset to detect 11 object classes in aerial imagery.

**Training Configuration**

| Parameter | Value |
|---|---|
| Model | YOLO11s |
| Image Size | 960 |
| Epochs | 100 |
| Batch Size | 8 |
| Optimizer | AdamW |
| Number of Classes | 11 |

**Detection Classes:** Pedestrian, People, Bicycle, Car, Van, Truck, Tricycle, Awning-tricycle, Bus, Motor, and Others.

The trained model weights are provided in `best.pt`.

**Reported Validation Results**

| Metric | Result |
|---|---:|
| Precision | 60.23% |
| Recall | 48.23% |
| mAP50 | 50.09% |
| mAP50-95 | 30.22% |

## 2. ByteTrack – Multi-Object Tracking

ByteTrack is used with YOLO11s detections to associate objects across consecutive frames.

It assigns tracking IDs and maintains object identities over time, including through some low-confidence detections.

Tracking parameters are configured in `bytetrack_custom.yaml`.

## 3. IBVS – Image-Based Visual Servoing

IBVS calculates drone motion commands using visual information extracted from the target's bounding box.

The implementation uses three image features:

- Horizontal target position.
- Vertical target position.
- Apparent target size.

The implementation uses a simplified translational IBVS model and returns three project-specific motion components: `r`, `f`, and `u`.

## Repository Structure

```text
VisDrone-Object-Detection-Tracking/
│
├── README.md
├── best.pt
├── data.yaml
├── train.py
├── detect.py
├── track.py
├── bytetrack_custom.yaml
├── z_ibvs.py
├── tello_emu.py
└── requirements-tello.txt
```

## Tello target-following emulator

[Watch the live tracking demo](demo/live-tracking-demo.mp4) · [Download the telemetry](demo/live-tracking-telemetry.csv)

The demo streams recorded VisDrone2019-MOT footage (`uav0000182_00000_v`) through the live input. It shows the locked target, the simulated Tello commands, and the hover response when the target is lost. [Footage source](https://github.com/VisDrone/VisDrone-Dataset)

Run these commands from the project folder with Python 3.10–3.12. The synthetic smoke test runs on the standard library and logs a moving target, an occlusion, and recovery under the same track ID.

```sh
python tello_emu.py --headless
```

Install the model and display dependencies in your project environment.

```sh
python -m pip install -r requirements-tello.txt
```

| Mode | Command | Behavior |
|---|---|---|
| Live webcam | `python tello_emu.py --camera 0` | Reads fresh webcam frames and drives the simulated drone while the target moves. |
| Live simulator feed | `python tello_emu.py --stream "rtsp://127.0.0.1:8554/camera" --target-class Car` | Tracks objects on the simulator's camera stream and applies commands to the local Tello flight model. Replace the example URL with your feed's RTSP or HTTP MJPEG address. |
| Synthetic demo | `python tello_emu.py` | A moving target and a distractor in a closed-loop scene with simulated detections. |
| Model-driven simulation | `python tello_emu.py --scene aerial.jpg --target-class Car` | The virtual camera pans and zooms with the drone's position. `best.pt` and ByteTrack infer boxes on every new camera frame. |
| Video replay | `python tello_emu.py --video test_video.mp4 --target-class Car` | The model reads recorded frames and drives a simulated pose. The recording plays back as captured. |

For the scene mode, use a local drone photo with a detectable object and room around it for the camera to move. The VisDrone2019-DET validation image `0000330_02801_d_0000814.jpg` works with `--target-class Car`. Omit `--target-class` to consider all classes. The emulator acquires the highest-confidence eligible track and keeps its ID until the run ends. Use `--target-id 2` to select a specific ID from a run with the same class filter. During loss, the emulator holds its position until the same ID reappears. [VisDrone dataset](https://github.com/VisDrone/VisDrone-Dataset)

Add `--virtual-camera` to a live source for a closed-loop demo. The simulated drone pans and zooms the incoming frames before inference while the objects in the feed continue to move. With the default live view, the overlay and telemetry show how the simulated pose responds to the camera feed. Live mode keeps the newest frame during inference, uses wall-clock timestamps in telemetry, and ends the simulated flight if the source stops delivering frames. A live MP4 plays the processed frames at the source's reported frame rate.

The overlay shows the selected box, image center, RC channels, and simulated position. Press **Q** or **Esc** to exit. Each run writes CSV telemetry to `tello_telemetry.csv`. Add `--headless --output demo.mp4` to export a recording without opening a window, `--log run.csv` to set the telemetry path, or `--frames 100` to cap the run length.

The controller uses `z_ibvs.py` to center the target and approach a box width of 20% of the image. The adapter maps its output to the Tello channel order of right, forward, up, and yaw. It reverses the project's horizontal sign and increases the forward gain for the emulator. The flight model uses fixed-heading translation and a flat image plane. Commands update a local simulated pose at fixed time steps. [Tello SDK 2.0 guide](https://dl-cdn.ryzerobotics.com/downloads/Tello/Tello%20SDK%202.0%20User%20Guide.pdf)

## Dataset

The project uses the VisDrone2019 dataset.

[VisDrone_dataset](https://drive.google.com/drive/folders/1erKOEj20wv62MosCMr_eJHG200EBQ9lf?usp=sharing)
## 🎥 Project Demo

Watch the project demonstration video:

[▶️ Watch Project Demo](https://drive.google.com/file/d/1UE5Uap--_7_yeaEwG-Sv6xtPFhWmS7fs/view?usp=sharing)

