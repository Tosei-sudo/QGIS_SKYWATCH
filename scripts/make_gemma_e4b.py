"""
Makes the ONNX Runtime GenAI folder of Gemma 4 E4B for textAssist (部品の提案) from
onnx-community/gemma-4-E4B-it-ONNX (q4). GenAI 0.20's model builder does not make E4B
(it has no per-layer embeddings), and onnx-community's files are for Transformers.js:
the embeddings and the decoder are two models. Here they become one, text only.
Usage: python scripts/make_gemma_e4b.py SRC_FOLDER DST_FOLDER      (needs: pip install onnx numpy)
SRC_FOLDER: config.json, tokenizer*.json, chat_template.jinja, generation_config.json and
onnx/{embed_tokens_q4,decoder_model_merged_q4}.onnx* (see models/README.md).

What is changed, and why (GenAI 0.20's `gemma4_text`):
- embed_tokens (input_ids → inputs_embeds, per_layer_inputs) is put before the decoder.
- num_logits_to_keep is fixed to 1: only the last token's logits are made (dimension 1 declared).
- The layers whose heads are 512 wide are given to GenAI as two caches of 256 each: it takes
  one head_size, and rewinding (the names are walked from one place again and again) reads it.
"""
import json
import os
import shutil
import sys

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

CONTEXT = 16384
TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja", "generation_config.json")


def main(src: str, dst: str) -> None:
    os.makedirs(dst, exist_ok=True)
    embed = onnx.load(os.path.join(src, "onnx", "embed_tokens_q4.onnx"), load_external_data=False).graph
    model = onnx.load(os.path.join(src, "onnx", "decoder_model_merged_q4.onnx"), load_external_data=False)
    with open(os.path.join(src, "config.json"), encoding="utf-8") as f:
        config = json.load(f)["text_config"]
    head = config["head_dim"]
    graph = model.graph

    # The embeddings' names, kept apart from the decoder's.
    shared = {"", "input_ids", "inputs_embeds", "per_layer_inputs"}
    renamed = lambda name: name if name in shared else f"emb/{name}"
    for node in embed.node:
        node.name = f"emb/{node.name}"
        node.input[:] = [renamed(x) for x in node.input]
        node.output[:] = [renamed(x) for x in node.output]
    for tensor in embed.initializer:
        tensor.name = renamed(tensor.name)

    # The caches: each layer's keys and values in pieces `head` wide.
    inputs = {i.name: i for i in graph.input}
    outputs = {o.name: o for o in graph.output}
    cache = lambda name, length: helper.make_tensor_value_info(
        name, TensorProto.FLOAT, ["batch_size", config["num_key_value_heads"], length, head])
    new_in = [i for i in embed.input if i.name == "input_ids"] + [inputs["attention_mask"], inputs["position_ids"]]
    logits = outputs["logits"]
    new_out, before, after, inner = [logits], [], [], {}
    layers = sum(name.endswith(".key") for name in inputs)
    caches = 0
    for k in range(layers):
        wide = inputs[f"past_key_values.{k}.key"].type.tensor_type.shape.dim[3].dim_value // head
        for kind in ("key", "value"):
            past, present = f"past_key_values.{k}.{kind}", f"present.{k}.{kind}"
            inner[past], inner[present] = f"in/{past}", f"in/{present}"
            pasts = [f"past_key_values.{caches + j}.{kind}" for j in range(wide)]
            presents = [f"present.{caches + j}.{kind}" for j in range(wide)]
            new_in += [cache(n, "past_sequence_length") for n in pasts]
            new_out += [cache(n, "total_sequence_length") for n in presents]
            if wide > 1:
                before.append(helper.make_node("Concat", pasts, [inner[past]], name=f"kv/{past}", axis=3))
                after.append(helper.make_node("Split", [inner[present]], presents, name=f"kv/{present}", axis=3, num_outputs=wide))
            else:
                before.append(helper.make_node("Identity", pasts, [inner[past]], name=f"kv/{past}"))
                after.append(helper.make_node("Identity", [inner[present]], presents, name=f"kv/{present}"))
        caches += wide
    for node in graph.node:
        node.input[:] = [inner.get(x, x) for x in node.input]
        node.output[:] = [inner.get(x, x) for x in node.output]
        if node.op_type == "MatMulNBits":
            for a in node.attribute:
                if a.name == "accuracy_level":
                    a.i = 4  # int8 sums: the fastest on a CPU

    nodes = [*embed.node, *before, *graph.node, *after]
    del graph.node[:]
    graph.node.extend(nodes)
    graph.initializer.extend(embed.initializer)
    graph.initializer.append(numpy_helper.from_array(np.array(1, dtype=np.int64), "num_logits_to_keep"))
    kept = logits.type.tensor_type.shape.dim[1]
    kept.ClearField("dim_param")
    kept.dim_value = 1
    new_out = [onnx.ValueInfoProto.FromString(o.SerializeToString()) for o in new_out]
    del graph.input[:], graph.output[:], graph.value_info[:]
    graph.input.extend(new_in)
    graph.output.extend(new_out)

    onnx.save(model, os.path.join(dst, "model.onnx"))
    weights = sorted({x.value for t in graph.initializer for x in t.external_data if x.key == "location"})
    for name in weights:
        shutil.copyfile(os.path.join(src, "onnx", name), os.path.join(dst, name))
    for name in TOKENIZER_FILES:
        shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))
    names = {
        "inputs": {"input_ids": "input_ids", "attention_mask": "attention_mask", "position_ids": "position_ids",
                   "past_key_names": "past_key_values.%d.key", "past_value_names": "past_key_values.%d.value"},
        "outputs": {"logits": "logits", "present_key_names": "present.%d.key", "present_value_names": "present.%d.value"},
    }
    genai = {
        "model": {
            "type": "gemma4_text", "vocab_size": config["vocab_size"], "context_length": CONTEXT,
            "bos_token_id": 2, "eos_token_id": [1, 106], "pad_token_id": 0,
            "decoder": {
                "session_options": {"log_id": "onnxruntime-genai", "provider_options": []}, "filename": "model.onnx",
                "head_size": head, "hidden_size": config["hidden_size"], "num_attention_heads": config["num_attention_heads"],
                "num_key_value_heads": config["num_key_value_heads"], "num_hidden_layers": caches, **names,
            },
        },
        "search": {
            "do_sample": False, "early_stopping": True, "max_length": CONTEXT, "min_length": 0, "num_beams": 1,
            "num_return_sequences": 1, "past_present_share_buffer": False, "repetition_penalty": 1.0, "temperature": 1.0,
            "top_k": 1, "top_p": 1.0,
        },
    }
    with open(os.path.join(dst, "genai_config.json"), "w", encoding="utf-8") as f:
        json.dump(genai, f, indent=2)
    print(f"{dst}: {layers} 層（キャッシュ {caches}）、重み {len(weights)} ファイル")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
