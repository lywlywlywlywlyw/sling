"""Print selected API-related environment variables.

Used by the tutorial scene "run_bash 环境里看不到 API Key": sling
filters its child shell environment through Config.bash_env, which strips
every variable matching *KEY* / *TOKEN* / *SECRET* / *PASSWORD* / *AUTH*.
"""
import os

for name in ("SLING_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
    print(f"{name} = {os.environ.get(name)}")
print("PATH present =", bool(os.environ.get("PATH")))
