"""Fixed local Pix2Text-MFR greedy ONNX inference over one source crop."""

import json

from .cache import MODELS


def predict(root, image):
    import numpy as np
    import onnxruntime as ort
    import tokenizers
    from PIL import Image
    from PIL import __version__ as pillow

    if {
        "numpy": np.__version__,
        "onnxruntime": ort.__version__,
        "pillow": pillow,
        "tokenizers": tokenizers.__version__,
    } != MODELS["pix"]["packages"]:
        raise ValueError("Pix2Text CPU package profile changed")
    cfg = json.loads((root / "preprocessor_config.json").read_bytes())
    gen = json.loads((root / "generation_config.json").read_bytes())
    with Image.open(image, formats=["PNG"]) as source:
        rgb = source.convert("RGB").resize(
            (cfg["size"]["width"], cfg["size"]["height"]),
            resample=Image.Resampling(cfg["resample"]),
        )
    value = (np.asarray(rgb).astype(np.float64) * cfg["rescale_factor"]).astype(np.float32)
    value -= np.asarray(cfg["image_mean"], dtype=np.float32)
    value /= np.asarray(cfg["image_std"], dtype=np.float32)
    batch = np.ascontiguousarray(value.transpose(2, 0, 1)[None, :, :, :])
    tokenizer = tokenizers.Tokenizer.from_file(str(root / "tokenizer.json"))
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.log_severity_level = 3

    def graph(name):
        session = ort.InferenceSession(
            str(root / name), options, providers=["CPUExecutionProvider"]
        )
        if session.get_providers() != ["CPUExecutionProvider"]:
            raise ValueError("Unexpected formula device")
        return session

    encoder = graph("encoder_model.onnx")
    decoder = graph("decoder_model.onnx")

    def infer():
        (hidden,) = encoder.run(["last_hidden_state"], {"pixel_values": batch})
        ids = [gen["decoder_start_token_id"]]
        for _ in range(min(512, gen["max_new_tokens"])):
            (logits,) = decoder.run(
                ["logits"],
                {"input_ids": np.asarray([ids], dtype=np.int64), "encoder_hidden_states": hidden},
            )
            ids.append(int(logits[0, -1].argmax()))
            if ids[-1] == gen["eos_token_id"]:
                break
        raw = tokenizer.decode(ids, skip_special_tokens=True)
        if json.loads((root / "tokenizer_config.json").read_bytes())[
            "clean_up_tokenization_spaces"
        ]:
            for old, new in (
                (" .", "."),
                (" ?", "?"),
                (" !", "!"),
                (" ,", ","),
                (" ' ", "'"),
                (" n't", "n't"),
                (" 'm", "'m"),
                (" 's", "'s"),
                (" 've", "'ve"),
                (" 're", "'re"),
            ):
                raw = raw.replace(old, new)
        return raw

    return infer
