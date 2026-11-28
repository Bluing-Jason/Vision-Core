# VisionCore local face detector

Bundled inference asset: `face_detection_yunet_2023mar.onnx` (OpenCV Zoo, YuNet).

- Official source: https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
- Official detector API: https://docs.opencv.org/4.x/df/d20/classcv_1_1FaceDetectorYN.html
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- License: MIT; original notice is retained in `LICENSE.YuNet.txt`.

The unmodified public model is used for face localisation only. No identity
recognition, biometric enrolment, or cloud inference is performed. Detection is
best effort and cannot guarantee that every face is found.

The VisionCore worker creates separate JPEG/H.264 derivatives. It applies a
close oval with a feathered Gaussian blur edge to detected face regions. Video
is normalised to 25 fps with a detector call on every output frame; source time
duration is retained within one frame and audio is transcoded to AAC when present.
Video clips longer than 120 seconds are rejected; originals are not overwritten.

Install the pinned isolated runtime with `python3 tools/install_face_privacy.py`.
The pinned CPU wheels support Python 3.9 through 3.12. On a host using Python
3.13 or newer, run the installer with an available Python 3.10, 3.11 or 3.12
interpreter; the installer does not install or replace system Python.
The first wheel installation needs a package index connection; inference does not.
