"""Local face engine regressions; only synthetic data/public optional sample.

Run all with the isolated runtime:
  .privacy-venv/Scripts/python.exe -m unittest tests.test_face_worker -v
Set VISIONCORE_FACE_TEST_IMAGE to the official OpenCV Lena sample for the
optional actual-face detection assertion. No external requests occur in tests.
"""
from __future__ import annotations

import hashlib
import importlib.util
from io import BytesIO
from io import StringIO
from contextlib import redirect_stderr
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from app import face_worker as face

ROOT=Path(__file__).resolve().parents[1]
MODEL=ROOT/'app/privacy_assets'/face.MODEL_NAME
_HAS_RUNTIME=all(importlib.util.find_spec(x) is not None for x in ('cv2','numpy','PIL'))
FFMPEG=os.environ.get('VISIONCORE_FFMPEG') or str(ROOT/'tools/media-diagnostics/toolchain/ffmpeg.exe')
FFPROBE=os.environ.get('VISIONCORE_FFPROBE') or str(ROOT/'tools/media-diagnostics/toolchain/ffprobe.exe')
_HAS_FFMPEG=Path(FFMPEG).is_file() and Path(FFPROBE).is_file()


class GuardTests(unittest.TestCase):
    def test_unknown_protocol_and_non_object_are_safe_fixed_errors(self):
        for request in ([],None,{'mode':'other'}):
            with self.assertRaises(face.FaceWorkerError) as raised:face.handle(request)
            self.assertEqual(raised.exception.reason,'invalid_request')

    def test_model_is_pinned_not_any_onnx_file(self):
        face.verify_model(MODEL)
        self.assertEqual(hashlib.sha256(MODEL.read_bytes()).hexdigest(),face.MODEL_SHA256)
        with tempfile.TemporaryDirectory() as tmp:
            bad=Path(tmp)/'different.onnx';bad.write_bytes(b'not-the-model')
            with self.assertRaises(face.FaceWorkerError) as raised:face.verify_model(bad)
            self.assertEqual(raised.exception.reason,'model_missing_or_invalid')

    def test_missing_source_and_source_output_collision_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'source.jpg';source.write_bytes(b'image')
            with self.assertRaises(face.FaceWorkerError):face._source({'source':str(source)},2)
            with self.assertRaises(face.FaceWorkerError):face._source({'source':str(source)+'missing'},100)
            with self.assertRaises(face.FaceWorkerError):face._output({'output':str(source)},source)

    def test_output_dimensions_never_upscale_and_remain_even(self):
        self.assertEqual(face.output_dimensions(704,576),(704,576))
        self.assertEqual(face.output_dimensions(3840,2160),(1920,1080))
        self.assertEqual(face.output_dimensions(720,1280),(606,1080))
        self.assertEqual(face.output_dimensions(641,481),(640,480))

    def test_cancel_kills_and_reaps_owned_children(self):
        child=face._spawn([sys.executable,'-c','import time;time.sleep(60)'],stdout=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
        face.stop_children()
        self.assertIsNotNone(child.poll());self.assertEqual(face._children,[])

    def test_installer_model_check_no_mutation(self):
        spec=importlib.util.spec_from_file_location('face_installer',ROOT/'tools/install_face_privacy.py')
        installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
        before=(MODEL.stat().st_mtime_ns,hashlib.sha256(MODEL.read_bytes()).digest())
        installer.verify_model(MODEL)
        self.assertEqual(before,(MODEL.stat().st_mtime_ns,hashlib.sha256(MODEL.read_bytes()).digest()))
        self.assertEqual(installer.PINS,{'opencv-python-headless':'4.10.0.84','numpy':'1.26.4','Pillow':'11.3.0'})

    def test_invalid_json_protocol_never_echoes_source_or_private_payload(self):
        result=subprocess.run([sys.executable,'-u',str(ROOT/'app/face_worker.py')],
            input=b'private-token/not-json',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(json.loads(result.stdout),{'ok':False,'reason':'invalid_request'})
        self.assertNotIn(b'private-token',result.stdout+result.stderr)

    def test_installer_rejects_unsupported_python_before_changing_runtime(self):
        spec=importlib.util.spec_from_file_location('face_installer_version',ROOT/'tools/install_face_privacy.py')
        installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
        for version in ((3,8,20),(3,13,1),(3,14,0)):
            with self.subTest(version=version),patch.object(installer.sys,'version_info',version), \
                 patch.object(installer,'verify_model') as model_check, \
                 patch.object(installer.venv,'EnvBuilder') as builder, \
                 redirect_stderr(StringIO()) as errors:
                self.assertEqual(installer.main([]),1)
                self.assertIn('Python 3.9 through 3.12',errors.getvalue())
                self.assertIn('no system packages were changed',errors.getvalue())
                model_check.assert_not_called();builder.assert_not_called()


@unittest.skipUnless(_HAS_RUNTIME,'The optional isolated face runtime is not installed in this interpreter')
class ImageTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from PIL import Image
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.source=self.folder/'source.png';self.output=self.folder/'masked.jpg'
        # Dense texture makes accidental blur of the background measurable.
        rng=np.random.default_rng(123)
        self.array=rng.integers(0,256,(180,240,3),dtype=np.uint8)
        Image.fromarray(self.array).save(self.source)
        self.before=self.source.read_bytes()

    def tearDown(self):
        face.stop_children();self.tmp.cleanup()

    def req(self,**values):
        return {'mode':'image','source':str(self.source),'output':str(self.output),'model_path':str(MODEL),**values}

    def test_face_oval_preserves_background_pixels_and_suppresses_detail(self):
        import numpy as np
        from PIL import Image
        image=Image.fromarray(self.array)
        face.soften_image(image,(80,50,70,90))
        changed=np.asarray(image)
        self.assertTrue(np.array_equal(self.array[:25,:],changed[:25,:]))
        self.assertTrue(np.array_equal(self.array[:,:45],changed[:,:45]))
        self.assertLess(changed[65:120,95:135].std(),self.array[65:120,95:135].std()*.3)
        # Rectangle corners outside the face oval stay less changed than its centre.
        self.assertLess(abs(changed[51,80].astype(int)-self.array[51,80]).sum(),
                        abs(changed[90,115].astype(int)-self.array[90,115]).sum())

    def test_image_is_jpeg_source_unchanged_and_known_face_is_processed(self):
        from PIL import Image
        class Known:
            def boxes(self,frame):return [(80,50,70,90)]
        result=face.process_image(self.req(expected_face=True),Known())
        self.assertEqual(result['faces'],1);self.assertEqual(result['frames'],1)
        self.assertEqual(self.source.read_bytes(),self.before)
        with Image.open(self.output) as image:
            self.assertEqual(image.format,'JPEG');self.assertEqual(image.size,(240,180))
            self.assertFalse(image.getexif());self.assertNotIn('icc_profile',image.info)

    def test_expected_face_without_region_fails_closed_and_leaves_no_output(self):
        class Nothing:
            def boxes(self,frame):return []
        with self.assertRaises(face.FaceWorkerError) as raised:face.process_image(self.req(expected_face=True),Nothing())
        self.assertEqual(raised.exception.reason,'face_not_localized')
        self.assertFalse(self.output.exists());self.assertEqual(self.source.read_bytes(),self.before)

    def test_valid_blank_can_have_no_detected_face_without_false_identity_claim(self):
        from PIL import Image
        Image.new('RGB',(320,320),(15,30,40)).save(self.source)
        result=face.process_image(self.req())
        self.assertEqual(result['faces'],0);self.assertTrue(self.output.is_file())

    def test_exif_orientation_is_applied_and_embedded_metadata_is_removed(self):
        from PIL import Image
        jpeg=self.folder/'rotated.jpg';exif=Image.Exif();exif[274]=6;exif[270]='private source metadata'
        Image.new('RGB',(120,80),(100,20,30)).save(jpeg,exif=exif)
        class Nothing:
            def boxes(self,frame):return []
        face.process_image(self.req(source=str(jpeg)),Nothing())
        with Image.open(self.output) as result:
            self.assertEqual(result.size,(80,120));self.assertFalse(result.getexif())
        self.assertNotIn(b'private source metadata',self.output.read_bytes())

    def test_corrupt_image_and_detector_error_never_copy_source_to_output(self):
        self.source.write_bytes(b'broken JPEG and private bytes')
        with self.assertRaises(face.FaceWorkerError):face.process_image(self.req())
        self.assertFalse(self.output.exists())
        self.source.write_bytes(self.before)
        class Failed:
            def boxes(self,frame):raise face.FaceWorkerError('face_detection_failed')
        with self.assertRaises(face.FaceWorkerError):face.process_image(self.req(),Failed())
        self.assertFalse(self.output.exists())

    def test_real_model_health_protocol_is_one_safe_json_message(self):
        result=subprocess.run([sys.executable,'-u',str(ROOT/'app/face_worker.py')],
            input=json.dumps({'mode':'health'}).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
        body=json.loads(result.stdout);self.assertTrue(body['ok']);self.assertEqual(body['model_sha256'],face.MODEL_SHA256)
        self.assertEqual(len(result.stdout.splitlines()),1)

    def test_installer_check_only_uses_real_pins_without_mutating_asset_or_marker(self):
        marker=ROOT/'.privacy-venv/visioncore-face-ready.json'
        if not marker.is_file():self.skipTest('The installed runtime readiness marker is required')
        paths=[MODEL,marker]
        before={p:(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).digest()) for p in paths}
        result=subprocess.run([sys.executable,str(ROOT/'tools/install_face_privacy.py'),'--check-only',
            '--ffmpeg',FFMPEG,'--ffprobe',FFPROBE],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
        self.assertIn(b'no files or settings were written',result.stdout)
        self.assertEqual(before,{p:(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).digest()) for p in paths})

    @unittest.skipUnless(os.environ.get('VISIONCORE_FACE_TEST_IMAGE'),'Optional public real-face sample path not supplied')
    def test_actual_public_face_sample_is_detected_masked_and_source_retained(self):
        source=Path(os.environ['VISIONCORE_FACE_TEST_IMAGE'])
        before=source.read_bytes()
        result=face.process_image(self.req(source=str(source),expected_face=True))
        self.assertGreater(result['faces'],0)
        self.assertEqual(source.read_bytes(),before)
        self.assertNotEqual(self.output.read_bytes(),before)


@unittest.skipUnless(_HAS_RUNTIME and _HAS_FFMPEG,'The isolated face runtime and actual FFmpeg are required')
class VideoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.source=self.folder/'source.mp4';self.output=self.folder/'masked.mp4'

    def tearDown(self):
        face.stop_children();self.tmp.cleanup()

    def make(self,*,audio=True,vfr=False):
        command=[FFMPEG,'-v','error','-nostdin','-y','-f','lavfi','-i','testsrc2=size=240x180:rate=25:duration=1']
        if audio:command+=['-f','lavfi','-i','sine=frequency=440:duration=1']
        if vfr:command+=['-vf',r"setpts=if(lt(N\,10)\,N*0.02\,(N-10)*0.05+0.2)/TB",'-fps_mode','vfr']
        command+=['-c:v','libx264','-pix_fmt','yuv420p','-threads','1']
        if audio:command+=['-c:a','aac']
        command+=[str(self.source)]
        result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))

    def req(self,**values):
        return {'mode':'video','source':str(self.source),'output':str(self.output),'model_path':str(MODEL),
                'ffmpeg_path':FFMPEG,'ffprobe_path':FFPROBE,**values}

    def test_every_output_frame_is_detected_and_audio_and_source_are_retained(self):
        self.make();before=self.source.read_bytes()
        class Known:
            calls=0
            def boxes(self,frame):self.calls+=1;return [(75,40,70,90)]
        detector=Known();result=face.process_video(self.req(),detector)
        self.assertEqual(result['frames'],detector.calls);self.assertEqual(result['faces'],result['frames'])
        self.assertEqual(result['frames_with_faces'],result['frames'])
        checked=face._probe(FFPROBE,self.output)
        self.assertEqual(checked['stream']['codec_name'],'h264');self.assertEqual(checked['stream']['pix_fmt'],'yuv420p')
        self.assertTrue(checked['audio']);self.assertAlmostEqual(checked['duration'],1,delta=.08)
        self.assertEqual(before,self.source.read_bytes())

    def test_variable_frame_rate_keeps_duration_and_no_audio_is_invented(self):
        self.make(audio=False,vfr=True);before=face._probe(FFPROBE,self.source)
        class Nothing:
            def boxes(self,frame):return []
        result=face.process_video(self.req(),Nothing())
        checked=face._probe(FFPROBE,self.output)
        self.assertFalse(checked['audio']);self.assertAlmostEqual(before['duration'],checked['duration'],delta=.08)
        self.assertGreater(result['frames'],10)

    def test_video_detection_failure_removes_partial_output_and_reaps_children(self):
        self.make()
        class Failed:
            def boxes(self,frame):raise face.FaceWorkerError('face_detection_failed')
        with self.assertRaises(face.FaceWorkerError) as raised:face.process_video(self.req(),Failed())
        self.assertEqual(raised.exception.reason,'face_detection_failed')
        self.assertFalse(self.output.exists());self.assertEqual(face._children,[])

    def test_overlong_video_is_rejected_before_decoding(self):
        self.make()
        with patch.object(face,'_run',return_value=json.dumps({'streams':[{'codec_type':'video','width':240,'height':180,'duration':121}]}).encode()):
            with self.assertRaises(face.FaceWorkerError) as raised:face.process_video(self.req())
        self.assertEqual(raised.exception.reason,'invalid_video_or_duration_limit')
        self.assertFalse(self.output.exists());self.assertEqual(face._children,[])


if __name__=='__main__':unittest.main()
