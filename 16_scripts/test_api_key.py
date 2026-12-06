#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
16_scripts/test_api_key.py - MiniMax API 连通性自测

用法（在本机命令行执行）：
    set MINIMAX_API_KEY=你的key
    python 16_scripts/test_api_key.py

或者直接把 key 填到下面的引号里再运行（测完请删掉，别提交）。

这个脚本会：
1. 查询可用模型列表（GET /v1/models）—— 验证 key 是否有效
2. 用最简请求实际调用一次 MiniMax-M3 —— 验证是否真能推理
3. 打印明确的中文诊断结论
"""
import os
import sys
import json
import urllib.request
import urllib.error

# ====== 在这里填你的 key（测完务必删掉，不要提交到 git）======
API_KEY = os.environ.get("MINIMAX_API_KEY", "")
BASE_URL = os.environ.get("MINIMAX_BASE_URL", "https://api.minimaxi.com/anthropic")
MODEL = os.environ.get("VISION_MODEL", "MiniMax-M3")
# =============================================================


def line(t):
    print(f"  {t}")


def test_models():
    """测试1：查询模型列表（验证 key 有效性）"""
    print("\n【测试1】查询可用模型列表 GET /v1/models")
    url = f"{BASE_URL}/v1/models"
    headers = {"x-api-key": API_KEY, "anthropic-version": "2023-06-01"}
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
            models = [m.get("id") for m in data.get("data", [])]
            line(f"✅ 成功（{r.status}）")
            line(f"   key 有效，共 {len(models)} 个模型可用")
            line(f"   MiniMax-M3 在列表中：{'是' if 'MiniMax-M3' in models else '否'}")
            return True
    except urllib.error.HTTPError as e:
        code = e.code
        body = e.read().decode("utf-8", errors="replace")[:200]
        line(f"❌ HTTP {code}: {body}")
        if code == 401:
            line("   → key 字符串无效（401），请检查是否复制完整")
        return False
    except Exception as e:
        line(f"❌ {type(e).__name__}: {e}")
        return False


def test_call():
    """测试2：实际调用一次（验证能否真正推理）"""
    print("\n【测试2】实际调用 MiniMax-M3  POST /v1/messages")
    url = f"{BASE_URL}/v1/messages"
    headers = {
        "x-api-key": API_KEY,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    body = {
        "model": MODEL,
        "max_tokens": 20,
        "messages": [{"role": "user", "content": "你好，请回复一个字"}],
    }
    try:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
            text = ""
            for blk in data.get("content", []):
                if blk.get("type") == "text":
                    text += blk.get("text", "")
            line(f"✅ 成功（{r.status}）")
            usage = data.get("usage", {})
            line(f"   模型回复: {text!r}")
            line(f"   token 用量: 输入 {usage.get('input_tokens')} / 输出 {usage.get('output_tokens')}")
            return True
    except urllib.error.HTTPError as e:
        code = e.code
        body = e.read().decode("utf-8", errors="replace")[:250]
        line(f"❌ HTTP {code}: {body}")
        if code == 402:
            line("   → 402 insufficient balance：这个 key 在当前模型/分组上没有可用额度")
        elif code == 401:
            line("   → 401：key 无效")
        elif code == 403:
            line("   → 403：key 无权限调用该模型")
        return False
    except Exception as e:
        line(f"❌ {type(e).__name__}: {e}")
        return False


def main():
    if not API_KEY:
        print("=" * 56)
        print("  请先设置 key：")
        print("    方式1: set MINIMAX_API_KEY=你的key  (再运行本脚本)")
        print("    方式2: 直接把 key 填到本文件顶部的 API_KEY 引号里")
        print("=" * 56)
        sys.exit(1)

    print("=" * 56)
    print(f"  MiniMax API 自测")
    print(f"  base_url : {BASE_URL}")
    print(f"  model    : {MODEL}")
    print(f"  key      : {API_KEY[:12]}...{API_KEY[-4:]}")
    print("=" * 56)

    m1 = test_models()
    m2 = test_call()

    print("\n" + "=" * 56)
    print("  诊断结论")
    print("=" * 56)
    if m1 and m2:
        line("✅ key 完全可用，能真正调用模型。")
        line("   系统可以启用真实 AI 分析。直接运行：")
        line("   python 13_backend/run_server.py")
    elif m1 and not m2:
        line("⚠️ key 有效，但实际调用被拒绝（最可能是 402）。")
        line("   这说明：key 字符串没问题，但「这个 key 在 MiniMax-M3")
        line("   模型上的可用额度/权限」有问题。请到 MiniMax 控制台：")
        line("   1) 费用中心 → 看 API 余额（不是账户总余额）")
        line("   2) API Keys → 看这个 key 的所属分组")
        line("   3) 确认该分组对 MiniMax-M3 有额度")
        line("   （你的钱可能在账户总余额，但没分配到这个 key 的分组）")
    elif not m1:
        line("❌ key 本身无效（连模型列表都查不到）。")
        line("   请检查 key 是否复制完整、是否过期。")
    print("=" * 56)


if __name__ == "__main__":
    main()
