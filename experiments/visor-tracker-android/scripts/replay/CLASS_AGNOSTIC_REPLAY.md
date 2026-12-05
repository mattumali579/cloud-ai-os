# Issue #40: class-independent candidate replay (not a release)

Base commit: `f97aa169409e09419371d89ae94d87db9135f4b0`.

## Why this experiment exists

The requested Visor behavior is to lock onto an arbitrary object selected by a
physical finger ray, without needing a semantic class. The checked-in YOLO26n
model has 80 class logits; it can omit objects that are not represented by one
of those categories. Changing the pointing thresholds cannot fix absent
candidates. This experiment tests only the candidate-generation stage.

## Reproduce offline

Use Python 3.12 with `numpy`, `opencv-python-headless` and `onnxruntime`.
Use the existing checked-in `yolo26n-seg.onnx` and download the two MobileSAM
ONNX assets from the linked model repository:

- https://huggingface.co/Acly/MobileSAM/resolve/main/mobile_sam_image_encoder.onnx
- https://huggingface.co/Acly/MobileSAM/resolve/main/sam_mask_decoder_multi.onnx

Expected SHA-256:
- YOLO: `0cf10e0d79ee4dfe50df60647f9457c8fdd3edb82a462d4643f864f16e3bc7c8`
- Encoder: `580f5fb648ea1062c0aabc26217aed56921985f03f0cbbd852bba81d760cc749`
- Decoder: `8976b90a87ba50a6a72217a5ff994f7d25ce16f2229fcc1ed259e1294c622ffe`

From the replay script directory:

```sh
python -m pip install numpy opencv-python-headless onnxruntime
python -m unittest -v test_class_agnostic_replay
python class_agnostic_replay.py --video 10942.mp4 --cases cases.json --encoder mobile_sam_image_encoder.onnx --decoder sam_mask_decoder_multi.onnx --yolo yolo26n-seg.onnx --output candidate_results.json --crop 0 438 1080 1878
```

The existing private recording and local benchmark cases are supplied by the
operator, not committed here. The crop applies to the 1080×2316 screen capture.
SAM prompts are a fixed 8×8 image grid, independent of the expected target.
Reference boxes are used only after inference. The YOLO port uses the checked-in
weights, nearest-neighbor letterboxing, 114-value padding, 0.25 confidence and
class-aware NMS. It is not the full Android production replay.

## Actual measured result, 10942 screen recording

4/4 candidate host unit tests passed. At least 0.50 bounding-box IoU constitutes a
candidate-coverage pass; this is **not** target-lock accuracy.

| Case | YOLO best box IoU | MobileSAM best box IoU |
| --- | ---: | ---: |
| 04 | 0.009 | 0.878 |
| 05 | 0.044 | 0.130 |
| 06 | 0.207 | 0.848 |
| 07 | 0.942 | 0.802 |
| 10 | 0.054 | 0.953 |
| 12 | 0.049 | 0.662 |
| 14 | 0.101 | 0.253 |

YOLO: 1/7. MobileSAM: 5/7. A denser 12×12 fixed grid also covered 5/7 (no additional targets); it increases inference work without fixing the missing coverage. The reference labels are provisional visual
estimates, not confirmed user intent. The experiment intentionally does not select
the highest-overlap proposal for a target at runtime.

## Geometry and release status

Separate host experiments using MoGe-2 estimated point maps and MediaPipe
world and image-space landmarks did not establish a correct target-lock path.
A preliminary run on JPEG-extracted keyframes found the laptop (0.604 box IoU)
with high-resolution joint depth. The direct decoder replay did not reproduce
the complete mask selection when strict single-pixel membership was used. A subsequent geometric mask-support check recovered the laptop on direct decoding (0.690 box IoU), but the overall gate still fails.

The committed `estimated_3d_replay.py` diagnostic uses direct source-frame
decoding, MoGe-2 ONNX at 672×896 / 2500 tokens for this recording, and
MediaPipe 0.10.21. It tests all 16 reference frames and reports 3D ray hits
as estimates only; it does not implement a temporal lock. The initial direct run recorded 0/7 correct mask selections. The updated mask-support diagnostic recorded 1/7 correct mask selections and geometric false hits on both reject cases; one of those also produced a selected mask. The intersection stage uses a proximity tolerance, not physically validated exact intersections.
Four of six detected likely-target hands were rejected for inconsistent
joint depths and one likely-target frame had no hand detection.

Three additional host unit tests passed: missing joint depth, inconsistent
joint depth, and preserving a non-forward measured direction without
fabricating a forward ray. Total host unit tests: 7/7; this is not real-device
acceptance. The experimental cropped-hand depth model and two hand-pose
alternatives likewise did not meet the target gate.

Reproduce the diagnostic with `scipy` and `mediapipe==0.10.21`, a MediaPipe
hand_landmarker.task asset, and the MoGe-2 small ONNX export:
https://huggingface.co/Ruicheng/moge-2-vits-normal-onnx/resolve/main/model.onnx
(SHA-256 `24eacb5dc7a2c54c7bc98f7de085ffbed79ad006ea5b664c2c2cdc02ff3a52f0`).
Run:

```sh
python estimated_3d_replay.py --video 10942.mp4 --cases cases.json --hand hand_landmarker.task --depth model.onnx --encoder mobile_sam_image_encoder.onnx --decoder sam_mask_decoder_multi.onnx --output estimated_3d_results.json --crop 0 438 1080 1878
```

The scene depth at finger landmarks frequently included background pixels. MainActivity.kt also explicitly describes CALIBRATE CENTER OBJECT as single-track apparent-height distance (D=D0×h0/h) and states there is no depth sensor. It does not calibrate the camera intrinsics or the scene/hand depth map.
The checked-in Android source also synthesizes a forward ray when valid
finger depth is missing or the reconstructed finger points sideways/backward.
That fabricated-ray behavior must not be accepted as calibrated 3D.

Do not ship an APK, enable an estimated ray as strict metric, or close #40 based
on this experiment. The next milestone is calibrated camera-space hand and
object depth at the same source frame, then true ray intersection and temporal
lock/release verification. These results are on the isolated experimental branch
and do not replace the installed Android pipeline.

An overlapping 2×2 hand-detector tile retry recovered one auxiliary CHECK frame,
but not the missing likely-target hand in case 04. It is not included in the
committed diagnostic and did not resolve the gate.
