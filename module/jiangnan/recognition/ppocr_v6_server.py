"""Python 3.13 worker hosting one requested PP-OCRv6 recognition model."""

import base64
import json
import os
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('PADDLE_PDX_MODEL_SOURCE', 'BOS')
os.environ.setdefault('GLOG_minloglevel', '2')
os.environ.setdefault('FLAGS_minloglevel', '2')
os.environ.setdefault('PADDLE_LOG_LEVEL', 'ERROR')

import cv2
import numpy as np


PREFIX = 'PPOCR_JSON '
MODEL_NAME = os.environ.get(
    'PPOCR_MODEL_NAME', 'PP-OCRv6_medium_rec'
)
MODEL_DIR = (
    Path(__file__).resolve().parents[3]
    / 'bin' / 'ppocr_models' / f'{MODEL_NAME}_infer'
)
MEDIUM_ONNX_REVISION = '50c7eacafc52fa7bcf4194e8cd08e46f8558504b'


def emit(value):
    sys.stdout.write(PREFIX + json.dumps(value, ensure_ascii=True) + '\n')
    sys.stdout.flush()


def decode_image(value):
    data = np.frombuffer(base64.b64decode(value), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('Unable to decode OCR image')
    return image


def result_value(result):
    payload = result.json
    if isinstance(payload, str):
        payload = json.loads(payload)
    payload = payload.get('res', payload)
    return (
        str(payload.get('rec_text', '')),
        float(payload.get('rec_score', 0.0)),
    )


def predict_ordered(model, images, batch_size=4):
    """Avoid padding every crop to the widest line; preserve caller order."""
    order = sorted(range(len(images)),
                   key=lambda index: images[index].shape[1] / images[index].shape[0])
    values = [None] * len(images)
    for start in range(0, len(order), batch_size):
        indices = order[start:start + batch_size]
        results = list(model.predict(input=[images[index] for index in indices],
                                     batch_size=len(indices)))
        if len(results) != len(indices):
            raise ValueError('PP-OCR result count does not match input crops')
        for index, result in zip(indices, results):
            values[index] = result_value(result)
    return values


class OpenVinoRecognition:
    """Run the official medium recognizer on an Intel GPU with PaddleX I/O."""

    def __init__(self, core, device):
        from huggingface_hub import hf_hub_download
        from openvino import Model, opset11
        from paddlex.inference.common.reader import ReadImage
        from paddlex.inference.models.text_recognition.processors import (
            CTCLabelDecode, OCRReisizeNormImg, ToBatch,
        )
        import yaml

        repository = 'PaddlePaddle/PP-OCRv6_medium_rec_onnx'
        cache = MODEL_DIR.parent / 'hub'

        def artifact(name):
            path = (cache / ('models--' + repository.replace('/', '--'))
                    / 'snapshots' / MEDIUM_ONNX_REVISION / name)
            if path.is_file():
                return str(path)
            return hf_hub_download(repository, name, revision=MEDIUM_ONNX_REVISION, cache_dir=cache)

        config_path = artifact('inference.yml')
        model_path = artifact('inference.onnx')
        with open(config_path, encoding='utf-8') as config_file:
            config = yaml.load(config_file, Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))
        transforms = config['PreProcess']['transform_ops']
        self._read = ReadImage(format=next(op['DecodeImage']['img_mode'] for op in transforms
                                           if 'DecodeImage' in op))
        self._resize = OCRReisizeNormImg(rec_image_shape=next(
            op['RecResizeImg']['image_shape'] for op in transforms if 'RecResizeImg' in op
        ))
        self._to_batch = ToBatch()
        self._shape = tuple(self._resize.rec_image_shape)
        self._decode = CTCLabelDecode(character_list=config['PostProcess']['character_dict'])
        config = {'INFERENCE_PRECISION_HINT': 'f32'}
        graph = core.read_model(model_path)
        logits = graph.get_results()[0].input_value(0)
        # Keep the full charset tensor on the GPU; CTC only needs the winning
        # character and score at each timestep. Stable ties match NumPy argmax.
        top = opset11.topk(logits, np.int32(1), axis=-1, mode='max', sort='value',
                           index_element_type='i32', stable=True)
        axis = np.array([-1], dtype=np.int32)
        reduced = Model([opset11.squeeze(top.output(i), axis) for i in (0, 1)],
                        graph.get_parameters())
        # Dynamic GPU shapes trigger expensive first-use kernel compilation.
        # Keep groups of up to four, without stretching any crop.
        cache_dir = MODEL_DIR.parent / 'openvino_cache'

        def compile_static(graph, size, width=None):
            fixed = graph.clone()
            fixed.reshape([size, *self._shape[:2], width or self._shape[-1]])
            try:
                return core.compile_model(fixed, device, dict(config, CACHE_DIR=str(cache_dir)))
            except (RuntimeError, OSError):
                return core.compile_model(fixed, device, config)

        try:
            self._single = compile_static(reduced, 1)
            self._gpu_scores = True
        except RuntimeError:
            self._single = compile_static(graph, 1)
            self._gpu_scores = False
        selected = reduced if self._gpu_scores else graph
        try:
            self._four = compile_static(selected, 4)
        except RuntimeError:
            self._four = None
        # Arbitrary widths are uncommon. CPU dynamic shapes preserve the
        # original resolution without stalling GPU compilation on each width.
        try:
            self._wide = core.compile_model(selected, 'CPU', dict(config, INFERENCE_NUM_THREADS=4))
        except RuntimeError:
            self._wide = core.compile_model(selected, device, config)

        # Common production/special-resident lines exceed the standard width.
        # Compile their exact PaddleX shapes off the request path. The dynamic
        # backend remains available during warmup and on unsupported hardware.
        import threading
        self._wide_single = {}

        def warm_lines():
            for w, h in ((570, 42), (495, 70)):
                width = int(self._shape[1] * (w / h))
                try:
                    compiled = compile_static(selected, 1, width)
                    self._infer(compiled, np.zeros((1, *self._shape[:2], width), np.float32))
                except (RuntimeError, ValueError, OSError):
                    continue
                self._wide_single[width] = compiled

        threading.Thread(target=warm_lines, name='ocr-wide-warmup', daemon=True).start()

    def predict(self, input, batch_size):
        rows = self._resize(self._read(imgs=input))
        # predict_ordered sorts by aspect ratio. A single long line should
        # not force the short rows to run at its padded width on the CPU.
        split = next((i for i, row in enumerate(rows)
                      if row.shape[-1] > self._shape[-1]), len(rows))
        result = self._standard(np.stack(rows[:split])) if split else []
        if split < len(rows):
            tensor = self._to_batch(rows[split:])[0]
            width = tensor.shape[-1]
            exact = getattr(self, '_wide_single', {})
            if len(tensor) == 1 and width in exact:
                try:
                    return result + self._infer(exact[width], tensor)
                except RuntimeError:
                    exact.pop(width, None)
            result.extend(self._infer(self._wide, tensor))
        return result

    def _standard(self, tensor):
        count = len(tensor)
        if count == 1 or self._four is None:
            return [self._infer(self._single, row[None])[0] for row in tensor]
        if count < 4:
            tensor = np.concatenate((tensor, np.zeros((4 - count, *self._shape), dtype=tensor.dtype)))
        return self._infer(self._four, tensor)[:count]

    def _infer(self, compiled, tensor):
        result = compiled([tensor])
        if self._gpu_scores:
            readings = self._decode.decode(result[1], result[0], is_remove_duplicate=True)
        else:
            texts, scores = self._decode([result[0]])
            readings = zip(texts, scores)
        return [SimpleNamespace(json={'rec_text': text, 'rec_score': score})
                for text, score in readings]


def openvino_gpu():
    if MODEL_NAME != 'PP-OCRv6_medium_rec':
        return None
    try:
        from openvino import Core
    except ModuleNotFoundError as exc:
        if exc.name == 'openvino':
            return None
        raise

    core = Core()
    for device in core.available_devices:
        if device.split('.')[0] == 'GPU':
            return OpenVinoRecognition(core, device)
    return None


def paddle_model(device='cpu'):
    from paddleocr import TextRecognition

    options = dict(
        model_name=MODEL_NAME,
        device=device,
        engine='paddle_static',
    )
    if device == 'cpu':
        # oneDNN has caused native Windows crashes during long scans.
        options.update(enable_mkldnn=False, cpu_threads=max(1, min(4, os.cpu_count() or 1)))
    # 已打包模型使用固定目录；tiny/small 首次使用时若尚未安装，
    # 交给 PaddleX 的官方模型缓存下载，之后会直接复用本地缓存。
    if MODEL_DIR.exists():
        options['model_dir'] = str(MODEL_DIR)
    return TextRecognition(**options)


def cuda_gpu():
    import paddle

    if paddle.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
        return paddle_model('gpu:0')
    return None


def select_model(force_cpu):
    failures = []
    if not force_cpu:
        for backend, factory in (('openvino_gpu', openvino_gpu), ('paddle_cuda', cuda_gpu)):
            try:
                model = factory()
                if model is not None:
                    predict_ordered(model, [np.zeros((48, 130, 3), dtype=np.uint8)])
                    return model, backend, ''
            except Exception as exc:
                failures.append(f'{backend}: {type(exc).__name__}')
    return paddle_model(), 'cpu', '; '.join(failures)


def main():
    model, backend, reason = select_model(os.environ.get('PPOCR_DEVICE') == 'cpu')
    emit({'event': 'ready', 'model': MODEL_NAME, 'backend': backend, 'fallback': reason})
    for line in sys.stdin:
        request = None
        try:
            request = json.loads(line)
            images = [decode_image(value) for value in request['images']]
            reason = ''
            try:
                values = predict_ordered(model, images)
            except Exception as exc:
                if backend == 'cpu':
                    raise
                reason = f'{backend}: {exc}'
                model, backend = paddle_model(), 'cpu'
                values = predict_ordered(model, images)
            emit({
                'id': request.get('id'),
                'texts': [value[0] for value in values],
                'scores': [value[1] for value in values],
                'backend': backend,
                'fallback': reason,
            })
        except Exception as exc:
            emit({
                'id': request.get('id') if request else None,
                'error': f'{type(exc).__name__}: {exc}',
                'traceback': traceback.format_exc(),
            })


if __name__ == '__main__':
    main()
