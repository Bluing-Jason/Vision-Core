"""Isolated, local image/video face soft-masking worker.

One JSON request on stdin, one safe JSON result on stdout. No platform imports,
network access, database access, or fallback to unmasked input. Detection is best
effort; a successful detector can still miss a face. The parent owns job scope,
atomic promotion, process-group cancellation and the wall-clock timeout.
"""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import warnings

MODEL_NAME = 'face_detection_yunet_2023mar.onnx'
MODEL_SHA256 = '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
POLICY_VERSION = 'visioncore-yunet-soft-v1'
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 300 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_DURATION = 120.0
VIDEO_FPS = 25
_children = []


class FaceWorkerError(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _runtime():
    try:
        import cv2
        import numpy as np
        from PIL import Image, ImageDraw, ImageFilter, ImageOps
        cv2.setNumThreads(1)
        return cv2, np, Image, ImageDraw, ImageFilter, ImageOps
    except (ImportError, OSError):
        raise FaceWorkerError('runtime_missing') from None


def verify_model(path):
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError()
        if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA256:
            raise ValueError()
        return path
    except (OSError, ValueError, TypeError):
        raise FaceWorkerError('model_missing_or_invalid') from None


class Detector:
    def __init__(self, model):
        self.cv2, self.np, *_ = _runtime()
        model = verify_model(model)
        try:
            self.net = self.cv2.FaceDetectorYN.create(str(model), '', (320, 320),
                .6, .3, 5000, self.cv2.dnn.DNN_BACKEND_OPENCV, self.cv2.dnn.DNN_TARGET_CPU)
        except Exception:
            raise FaceWorkerError('detector_unavailable') from None

    def boxes(self, image):
        """BGR ndarray -> boxes in the original frame's coordinates."""
        height, width = image.shape[:2]
        scale = min(1.0, 1600 / max(width, height))
        sample = image if scale == 1 else self.cv2.resize(image,
            (max(1, round(width*scale)), max(1, round(height*scale))), interpolation=self.cv2.INTER_AREA)
        sh, sw = sample.shape[:2]
        try:
            self.net.setInputSize((sw, sh))
            _, found = self.net.detect(sample)
        except Exception:
            raise FaceWorkerError('face_detection_failed') from None
        if found is None:
            return []
        result = []
        for face in found:
            x, y, w, h = [float(v) for v in face[:4]]
            x, w = x*width/sw, w*width/sw
            y, h = y*height/sh, h*height/sh
            if not all(math.isfinite(v) for v in (x,y,w,h)) or min(w,h) <= 0:
                raise FaceWorkerError('invalid_face_bounds')
            result.append((x,y,w,h))
        return result


def soften_image(image, box):
    """Close oval with a feathered edge, matching the requested AIBox effect."""
    _, _, Image, ImageDraw, ImageFilter, _ = _runtime()
    x,y,w,h = box
    if not all(math.isfinite(v) for v in box) or min(w,h)<=0:
        raise FaceWorkerError('invalid_face_bounds')
    blur = max(1.5,min(w,h)*.075)
    feather = max(.8,min(w,h)*.035)
    oval = (x-w*.035,y-h*.055,x+w*1.035,y+h*1.055)
    fringe = math.ceil(feather*3)
    left,top=max(0,math.floor(oval[0])-fringe),max(0,math.floor(oval[1])-fringe)
    right,bottom=min(image.width,math.ceil(oval[2])+fringe),min(image.height,math.ceil(oval[3])+fringe)
    if right<=left or bottom<=top:
        raise FaceWorkerError('invalid_face_bounds')
    mask=Image.new('L',(right-left,bottom-top),0)
    ImageDraw.Draw(mask).ellipse((oval[0]-left,oval[1]-top,oval[2]-left,oval[3]-top),fill=255)
    mask=mask.filter(ImageFilter.GaussianBlur(feather))
    padding=math.ceil(blur*3)
    context=(max(0,left-padding),max(0,top-padding),min(image.width,right+padding),min(image.height,bottom+padding))
    altered=image.crop(context).filter(ImageFilter.GaussianBlur(blur))
    altered=altered.crop((left-context[0],top-context[1],right-context[0],bottom-context[1]))
    image.paste(altered,(left,top),mask)


def redact_frame(frame, detector):
    """Detect on every supplied BGR frame; mask only detected face ovals."""
    cv2,np,Image,*_ = _runtime()
    boxes=detector.boxes(frame)
    if not boxes:
        return frame,0
    image=Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
    for box in boxes:
        soften_image(image,box)
    return cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR),len(boxes)


def _source(request, maximum):
    try:
        value=request['source']
        if not isinstance(value,str) or not value or '\x00' in value:
            raise ValueError()
        source=Path(value).resolve(strict=True)
        if not source.is_file() or not 0<source.stat().st_size<=maximum:
            raise ValueError()
        return source
    except (OSError,ValueError,KeyError,TypeError):
        raise FaceWorkerError('source_missing_or_too_large') from None


def _output(request, source):
    try:
        value=request['output']
        if not isinstance(value,str) or not value or '\x00' in value:
            raise ValueError()
        output=Path(value).absolute()
        if output.is_symlink() or output.exists() or output.resolve()==source:
            raise ValueError()
        if not output.parent.is_dir():
            raise ValueError()
        return output
    except (OSError,ValueError,KeyError,TypeError):
        raise FaceWorkerError('invalid_output') from None


def process_image(request, detector=None):
    cv2,np,Image,_,ImageFilter,ImageOps = _runtime()
    source=_source(request,MAX_IMAGE_BYTES)
    output=_output(request,source)
    detector=detector or Detector(request['model_path'])
    try:
        with source.open('rb') as stream:
            content=stream.read(MAX_IMAGE_BYTES+1)
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as opened:
                if opened.format not in ('JPEG','PNG'):
                    raise FaceWorkerError('unsupported_image')
                if not 0<opened.width*opened.height<=MAX_PIXELS:
                    raise FaceWorkerError('image_pixel_limit')
                image=ImageOps.exif_transpose(opened).convert('RGB')
        if request.get('face_crop') is True:
            image=image.filter(ImageFilter.GaussianBlur(max(1.5,min(image.size)*.075)))
            count=1
        else:
            boxes=detector.boxes(cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR))
            if request.get('expected_face') is True and not boxes:
                raise FaceWorkerError('face_not_localized')
            for box in boxes:
                soften_image(image,box)
            count=len(boxes)
        # The caller provides a private unfinished filename; JPEG is explicit and
        # metadata/embedded EXIF thumbnails are not copied from the source.
        with output.open('xb') as stream:
            image.save(stream,format='JPEG',quality=90)
        if not 0<output.stat().st_size<=MAX_IMAGE_BYTES:
            raise FaceWorkerError('output_size_limit')
        return {'ok':True,'faces':count,'frames':1,'width':image.width,'height':image.height}
    except FaceWorkerError:
        _discard(output);raise
    except Exception:
        _discard(output);raise FaceWorkerError('image_processing_failed') from None


def _discard(path):
    try:
        if path.is_file() and not path.is_symlink():
            path.unlink()
    except OSError:
        pass


def _binary(request,key):
    value=request.get(key)
    if not isinstance(value,str) or not value or '\x00' in value:
        raise FaceWorkerError('ffmpeg_missing')
    return value


def _run(command,timeout=30):
    child=None
    try:
        child=_spawn(command,stdout=subprocess.PIPE,stdin=subprocess.DEVNULL)
        output,_=child.communicate(timeout=timeout)
        if child.returncode:
            raise FaceWorkerError('video_processing_failed')
        return output
    except subprocess.TimeoutExpired:
        if child:
            child.kill();child.wait(timeout=5)
        raise FaceWorkerError('video_processing_timeout') from None
    except OSError:
        raise FaceWorkerError('ffmpeg_missing') from None
    finally:
        if child:
            if child.poll() is None:
                child.kill();child.wait(timeout=5)
            if child in _children:_children.remove(child)
            for stream in (child.stdin,child.stdout,child.stderr):
                if stream:stream.close()


def _probe(binary,path):
    try:
        body=_run([binary,'-v','error','-show_format','-show_streams','-of','json',str(path)])
        if len(body)>1_000_000:
            raise ValueError()
        data=json.loads(body)
        streams=data.get('streams',[])
        video=next(s for s in streams if s.get('codec_type')=='video')
        duration=float(video.get('duration') or data.get('format',{}).get('duration'))
        width,height=int(video['width']),int(video['height'])
        rotation=float(video.get('tags',{}).get('rotate',0))
        for side in video.get('side_data_list',[]):
            if 'rotation' in side:
                rotation=float(side['rotation'])
        if round(abs(rotation))%180==90:
            width,height=height,width
        if not (0<width*height<=MAX_PIXELS and math.isfinite(duration) and 0<duration<=MAX_DURATION):
            raise ValueError()
        return {'width':width,'height':height,'duration':duration,'stream':video,
                'audio':any(s.get('codec_type')=='audio' for s in streams)}
    except (ValueError,TypeError,KeyError,StopIteration,OverflowError):
        raise FaceWorkerError('invalid_video_or_duration_limit') from None


def output_dimensions(width,height):
    scale=min(1.0,1920/width,1080/height)
    return max(2,int(width*scale)//2*2),max(2,int(height*scale)//2*2)


def _spawn(command,**kwargs):
    try:
        child=subprocess.Popen(command,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,**kwargs)
        _children.append(child)
        return child
    except OSError:
        raise FaceWorkerError('ffmpeg_missing') from None


def stop_children():
    for child in list(_children):
        try:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
        except (OSError,subprocess.TimeoutExpired):
            pass
        for stream in (child.stdin,child.stdout,child.stderr):
            try:
                if stream:stream.close()
            except OSError:
                pass
    _children.clear()


def process_video(request,detector=None):
    _,np,*_=_runtime()
    source=_source(request,MAX_VIDEO_BYTES)
    output=_output(request,source)
    ffmpeg=_binary(request,'ffmpeg_path');ffprobe=_binary(request,'ffprobe_path')
    info=_probe(ffprobe,source)
    width,height=output_dimensions(info['width'],info['height'])
    detector=detector or Detector(request['model_path'])
    duration=info['duration'];deadline=time.monotonic()+600
    frames=faces=frames_with_faces=0
    decoder=encoder=None
    try:
        decoder=_spawn([ffmpeg,'-hide_banner','-loglevel','error','-xerror','-nostdin','-threads','1',
            '-i',str(source),'-map','0:v:0','-an','-sn','-dn','-t',str(duration),
            '-vf',f'scale={width}:{height}:flags=bilinear,fps={VIDEO_FPS}',
            '-pix_fmt','bgr24','-f','rawvideo','pipe:1'],stdout=subprocess.PIPE,stdin=subprocess.DEVNULL)
        command=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-n','-threads','1',
            '-f','rawvideo','-pix_fmt','bgr24','-s',f'{width}x{height}','-r',str(VIDEO_FPS),'-i','pipe:0']
        if info['audio']:
            command+=['-i',str(source),'-map','0:v:0','-map','1:a?','-c:a','aac','-b:a','128k','-af','apad']
        else:
            command+=['-map','0:v:0','-an']
        command+=['-map_metadata','-1','-map_chapters','-1','-c:v','libx264','-threads','1',
            '-preset','veryfast','-crf','23','-pix_fmt','yuv420p','-movflags','+faststart',
            '-t',str(duration),'-f','mp4',str(output)]
        encoder=_spawn(command,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL)
        frame_bytes=width*height*3
        while True:
            if time.monotonic()>deadline:
                raise FaceWorkerError('video_processing_timeout')
            data=decoder.stdout.read(frame_bytes)
            if not data:
                break
            # Buffered pipes normally fill the requested count, but short reads
            # are legal. Assemble exactly one complete frame before detection.
            while len(data)<frame_bytes:
                more=decoder.stdout.read(frame_bytes-len(data))
                if not more:
                    raise FaceWorkerError('truncated_video_frame')
                data+=more
            frame=np.frombuffer(data,dtype=np.uint8).reshape(height,width,3)
            frame,count=redact_frame(frame,detector)
            encoder.stdin.write(frame.tobytes())
            frames+=1;faces+=count;frames_with_faces+=bool(count)
            if frames>math.ceil(duration*VIDEO_FPS)+3 or frames>MAX_DURATION*VIDEO_FPS+3:
                raise FaceWorkerError('video_frame_limit')
            if frames%25==0 and output.exists() and output.stat().st_size>MAX_VIDEO_BYTES:
                raise FaceWorkerError('output_size_limit')
        encoder.stdin.close();encoder.stdin=None
        decoder.stdout.close();decoder.stdout=None
        if decoder.wait(timeout=30)!=0 or encoder.wait(timeout=60)!=0 or frames<1:
            raise FaceWorkerError('video_processing_failed')
        if request.get('expected_face') is True and not faces:
            raise FaceWorkerError('face_not_localized')
        if not 0<output.stat().st_size<=MAX_VIDEO_BYTES:
            raise FaceWorkerError('output_size_limit')
        checked=_probe(ffprobe,output)
        if checked['stream'].get('codec_name')!='h264' or checked['stream'].get('pix_fmt')!='yuv420p':
            raise FaceWorkerError('invalid_video_output')
        if checked['audio']!=info['audio'] or abs(checked['duration']-duration)>max(.25,duration*.01):
            raise FaceWorkerError('video_duration_mismatch')
        _run([ffmpeg,'-v','error','-xerror','-nostdin','-threads','1','-i',str(output),
              '-map','0:v:0','-an','-f','null','-'],timeout=60)
        return {'ok':True,'faces':faces,'frames':frames,'frames_with_faces':frames_with_faces,
                'width':width,'height':height,'duration':checked['duration']}
    except FaceWorkerError:
        stop_children();_discard(output);raise
    except (BrokenPipeError,OSError,subprocess.TimeoutExpired):
        stop_children();_discard(output);raise FaceWorkerError('video_processing_failed') from None
    except Exception:
        stop_children();_discard(output);raise FaceWorkerError('video_processing_failed') from None
    finally:
        stop_children()


def handle(request):
    if not isinstance(request,dict):
        raise FaceWorkerError('invalid_request')
    mode=request.get('mode')
    if mode not in ('health','image','video'):
        raise FaceWorkerError('invalid_request')
    model=request.get('model_path') or str(Path(__file__).with_name('privacy_assets')/MODEL_NAME)
    request={**request,'model_path':model}
    if mode=='health':
        cv2,np,*_=_runtime()
        detector=Detector(model)
        detector.boxes(np.zeros((320,320,3),dtype=np.uint8))
        return {'ok':True,'faces':0,'frames':0,'model_sha256':MODEL_SHA256,'policy':POLICY_VERSION,
                'opencv_version':cv2.__version__}
    if mode=='image':return process_image(request)
    return process_video(request)


def _terminated(signum,frame):
    stop_children()
    raise FaceWorkerError('cancelled')


def main():
    signal.signal(signal.SIGTERM,_terminated)
    if hasattr(signal,'SIGINT'):signal.signal(signal.SIGINT,_terminated)
    result=None
    try:
        raw=sys.stdin.buffer.read(65537)
        if len(raw)>65536:raise FaceWorkerError('invalid_request')
        try:
            request=json.loads(raw)
        except (ValueError,UnicodeError):
            raise FaceWorkerError('invalid_request') from None
        result=handle(request)
    except FaceWorkerError as exc:
        result={'ok':False,'reason':exc.reason}
    except BaseException:
        result={'ok':False,'reason':'face_processing_failed'}
    finally:
        stop_children()
    sys.stdout.write(json.dumps(result,separators=(',',':'))+'\n');sys.stdout.flush()
    return 0 if result['ok'] else 1


if __name__=='__main__':
    raise SystemExit(main())
