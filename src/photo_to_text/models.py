"""Локальные адаптеры. Входом всегда служат пиксели одного фрагмента."""

import io
import math
import os
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
import yaml
from PIL import Image

from .assets import check

Reader = Callable[[Image.Image], str]


def disable_network_features():
    # До первого импорта сред выполнения, включая импорт ONNX из внешних пакетов.
    os.environ.update(
        ORT_DISABLE_TELEMETRY="1",
        HF_HUB_OFFLINE="1",
        HF_DATASETS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        DO_NOT_TRACK="1",
        TOKENIZERS_PARALLELISM="false",
    )


def decode_ctc(indices, alphabet: list[str]) -> str:
    last = 0
    out = []
    for idx in indices:
        if idx and idx != last:
            out.append(alphabet[idx])
        last = idx
    return "".join(out)


def onnx_reader(folder: Path) -> Reader:
    import onnxruntime as ort

    ort.disable_telemetry_events()
    cfg = yaml.safe_load((folder / "inference.yml").read_text(encoding="utf-8"))
    ops = cfg["PreProcess"]["transform_ops"]
    _, h, min_width = next(op["RecResizeImg"]["image_shape"] for op in ops if "RecResizeImg" in op)
    alphabet = ["", *cfg["PostProcess"]["character_dict"], " "]
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 4
    opt.inter_op_num_threads = 1
    opt.log_severity_level = 3
    opt.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(
        str(folder / "inference.onnx"), opt, providers=["CPUExecutionProvider"]
    )
    if session.get_outputs()[0].shape[-1] != len(alphabet):
        raise ValueError("Размер словаря расходится с выходом модели")
    key = session.get_inputs()[0].name

    def recognize(image: Image.Image) -> str:
        # PaddleOCR RecResizeImg: BGR, сохранение пропорций и правый паддинг.
        w = min(3200, math.ceil(h * image.width / image.height))
        padding_ratio = 1.5 if folder.name == "v6-ru" else 1.0
        width = min(3200, max(min_width, math.ceil(w * padding_ratio)))
        bgr = np.asarray(image.convert("RGB"))[:, :, ::-1]
        pixels = cv2.resize(bgr, (w, h)).astype(np.float32)
        tensor = np.zeros((1, 3, h, width), dtype=np.float32)
        tensor[0, :, :, :w] = (pixels / 127.5 - 1).transpose(2, 0, 1)
        scores = session.run(None, {key: tensor})[0]
        return decode_ctc(scores[0].argmax(axis=-1), alphabet)

    return recognize


def trocr_reader(folder: Path) -> Reader:
    import torch
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel

    torch.set_num_threads(4)
    processor = TrOCRProcessor.from_pretrained(folder, local_files_only=True)
    model = VisionEncoderDecoderModel.from_pretrained(
        folder, local_files_only=True, use_safetensors=True
    ).eval()

    @torch.inference_mode()
    def recognize(image: Image.Image) -> str:
        pixels = processor(images=image.convert("RGB"), return_tensors="pt").pixel_values
        ids = model.generate(
            pixels,
            max_length=65,
            num_beams=1,
            do_sample=False,
            use_cache=True,
            length_penalty=1.0,
            early_stopping=False,
            no_repeat_ngram_size=0,
        )
        return processor.batch_decode(
            ids, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )[0]

    return recognize


def vl_reader(folder: Path) -> Reader:
    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template

    model, processor = load(str(folder.resolve()), trust_remote_code=False)
    prompt = apply_chat_template(processor, model.config, "OCR:", num_images=1)

    def recognize(image: Image.Image) -> str:
        return generate(
            model,
            processor,
            prompt,
            image=[image.convert("RGB")],
            max_tokens=160,
            temperature=0.0,
            verbose=False,
        ).text

    return recognize


def apple_reader() -> Reader:
    import objc
    import Vision
    from Foundation import NSData, NSDictionary

    def recognize(image: Image.Image) -> str:
        with objc.autorelease_pool():
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setRecognitionLanguages_(["en-US", "ru-RU"])
            request.setUsesLanguageCorrection_(False)
            data = NSData.dataWithBytes_length_(buf.getvalue(), buf.tell())
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
                data, NSDictionary.dictionary()
            )
            ok, error = handler.performRequests_error_([request], None)
            if not ok:
                raise ValueError(f"Apple Vision не обработал изображение ({error})")
            # На вход всегда приходит одна строка, которую Vision может разбить на слова.
            words = sorted(request.results(), key=lambda box: box.boundingBox().origin.x)
            return " ".join(str(c.string()) for box in words for c in box.topCandidates_(1))

    return recognize


def load_reader(name: str) -> Reader:
    disable_network_features()
    if name == "apple":
        return apple_reader()
    folder = check(name)
    return {"vl": vl_reader, "trocr": trocr_reader}.get(name, onnx_reader)(folder)
