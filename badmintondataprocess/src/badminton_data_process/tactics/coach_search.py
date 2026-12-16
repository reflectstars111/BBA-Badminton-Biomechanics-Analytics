"""In-process Mandarin question routing for installations without an Ollama server."""
from functools import lru_cache
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parents[4] / "weights/coach/bge-small-zh-v1.5"
EXAMPLES = {
    "杀球": ("重扣之后还有连续进攻的机会吗", "我大力下压之后为什么接不上下一拍", "扣杀后的跟进"),
    "网前小球": ("我在网口搓过去的球对手怎么处理", "放短到网前后对手会起高球吗", "贴网回放的效果"),
    "高远球": ("打到对手后场底线的高球", "我把球拉到后场之后对手怎么回"),
    "吊球": ("从后场轻轻把球吊到前场", "后场突然收力放短的效果"),
    "挑球": ("我在前场往后场起高球", "被动向上挑到后场后怎么办"),
    "平抽": ("双方快速水平对抽", "平快对攻的片段"),
    "挡小球": ("接杀轻挡回网前", "接对方扣杀挡回去"),
    "发球": ("开局第一拍怎么处理", "我开球后第三拍怎么衔接"),
    "扑球": ("在网上直接扑下去", "对手回球过高上网封扑"),
    "推球": ("网前推到后场空当", "推后场"),
}


@lru_cache(maxsize=1)
def _load(directory):
    from transformers import AutoTokenizer, AutoModel
    import torch

    tokenizer = AutoTokenizer.from_pretrained(str(directory), local_files_only=True, trust_remote_code=False)
    model = AutoModel.from_pretrained(str(directory), local_files_only=True, trust_remote_code=False,
                                      use_safetensors=True).eval()

    def embed(sentences):
        encoded = tokenizer(sentences, padding=True, truncation=True, max_length=96, return_tensors="pt")
        with torch.inference_mode():
            output = model(**encoded).last_hidden_state[:, 0]
            return torch.nn.functional.normalize(output, dim=1).cpu().numpy()
    examples = [s for phrases in EXAMPLES.values() for s in phrases]
    return embed, embed(examples)


def semantic_topic(question):
    if not (MODEL / "model.safetensors").is_file():
        return None
    embed, bank = _load(MODEL)
    scores = bank @ embed([question])[0]
    labels = np.array([key for key, phrases in EXAMPLES.items() for _ in phrases])
    ordered = sorted(((float(scores[labels == key].max()), key) for key in EXAMPLES), reverse=True)
    if ordered[0][0] < .62 or ordered[0][0] - ordered[1][0] < .025:
        return None
    return ordered[0][1]
