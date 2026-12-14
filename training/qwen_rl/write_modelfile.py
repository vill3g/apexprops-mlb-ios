import sys
sys.path.insert(0, "/home/Vill3/qwen_rl")
import merge_adapter

gguf = "/home/Vill3/qwen_rl/output/qwen14b_gguf_gguf/Qwen3-14B.Q4_K_M.gguf"
mf = "/home/Vill3/qwen_rl/output/Modelfile"
with open(mf, "w", encoding="utf-8") as f:
    f.write(merge_adapter.MODELFILE_BODY.format(gguf_path=gguf, system_prompt=merge_adapter.SYSTEM_PROMPT))
print("Modelfile written:", mf)
