"""Run the published PP-FormulaNet-S graph with the frozen PaddleX 3.0.0 processors."""

import ast
import hashlib
import json
import math
import re
import typing
from importlib.metadata import distribution, version

PROCESSORS = "e94cca45e55ecf4f4b48bdd0019309c6ad937089ae45d23cd0bf8a69c35e6056"
CLASSES = {
    "LatexImageFormat",
    "ToBatch",
    "UniMERNetImgDecode",
    "UniMERNetDecode",
    "UniMERNetTestTransform",
}
PACKAGES = {
    "numpy": "1.26.4",
    "paddlepaddle": "3.0.0",
    "Pillow": "11.3.0",
    "PyYAML": "6.0.2",
    "tokenizers": "0.21.4",
    "paddlex": "3.0.0",
}


def processors(cv2, np):
    from PIL import Image, ImageOps
    from tokenizers import AddedToken, Tokenizer

    # Only load published, digest-pinned classes. The full PaddleX initializer also
    # registers unrelated network/download backends and requires a different pandas ABI.
    source = distribution("paddlex").locate_file(
        "paddlex/inference/models/formula_recognition/processors.py"
    )
    with source.open("rb") as stream:
        code = stream.read(256 * 1024 + 1)
    if hashlib.sha256(code).hexdigest() != PROCESSORS:
        raise ValueError("PaddleX formula processor release changed")
    tree = ast.parse(code)
    tree.body = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in CLASSES]
    if {n.name for n in tree.body} != CLASSES:
        raise ValueError("Missing official PaddleX processor")
    for node in tree.body:
        node.decorator_list = []  # Registration/timing and optional-dependency checks only.
    scope = dict(
        cv2=cv2,
        np=np,
        json=json,
        math=math,
        re=re,
        Image=Image,
        ImageOps=ImageOps,
        AddedToken=AddedToken,
        TokenizerFast=Tokenizer,
    )
    scope.update(
        {
            name: getattr(typing, name)
            for name in ("Any", "Dict", "List", "Optional", "Tuple", "Union")
        }
    )
    exec(compile(tree, "paddlex-3.0.0-formula-processors", "exec"), scope)
    return scope


def predict(root, image):
    import cv2
    import numpy as np
    import paddle
    import yaml
    from paddle import inference

    if (
        paddle.is_compiled_with_cuda()
        or cv2.__version__ != "4.10.0"
        or any(version(k) != v for k, v in PACKAGES.items())
    ):
        raise ValueError("Paddle CPU package profile changed")
    cv2.setNumThreads(1)
    ops = processors(cv2, np)
    model = yaml.safe_load((root / "inference.yml").read_bytes())
    trans = model["PreProcess"]["transform_ops"]
    decode = ops["UniMERNetImgDecode"](**trans[0]["UniMERNetImgDecode"])
    transform = ops["UniMERNetTestTransform"]()
    format_image = ops["LatexImageFormat"]()
    batch = ops["ToBatch"]()
    tokenizer = ops["UniMERNetDecode"](character_list=model["PostProcess"]["character_dict"])
    cfg = inference.Config(str(root / "inference.json"), str(root / "inference.pdiparams"))
    cfg.disable_gpu()
    cfg.disable_mkldnn()
    cfg.set_cpu_math_library_num_threads(4)
    cfg.disable_glog_info()
    graph = inference.create_predictor(cfg)
    (inp,) = graph.get_input_names()
    (out,) = graph.get_output_names()

    def infer():
        bgr = cv2.imdecode(np.fromfile(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        (x,) = batch(format_image(transform(decode([rgb]))))
        if x.shape != (1, 1, 384, 384) or x.dtype != np.float32:
            raise ValueError("Unexpected formula input")
        graph.get_input_handle(inp).copy_from_cpu(x)
        graph.run()
        ids = graph.get_output_handle(out).copy_to_cpu()
        if ids.ndim != 2 or ids.shape[0] != 1 or ids.shape[1] > 2048 or ids.dtype.kind not in "iu":
            raise ValueError("Unexpected formula tokens")
        (latex,) = tokenizer(ids)
        return latex

    return infer
