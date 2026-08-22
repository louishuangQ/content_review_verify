#!/usr/bin/env python3
"""Content Review Verify API 启动入口

用法:
    python run.py                    # 默认 0.0.0.0:8900
    python run.py --port 9000        # 自定义端口
    python run.py --test             # 运行测试
"""
import sys
import os
import argparse

# 将项目根目录加入 path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    parser = argparse.ArgumentParser(description="Content Review Verify API v1.0.0")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8900)
    parser.add_argument("--test", action="store_true", help="运行测试用例")
    args = parser.parse_args()

    if args.test:
        # 运行测试
        import subprocess
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/", "-v"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
        sys.exit(result.returncode)

    import uvicorn
    print(f"\n{'='*60}")
    print(f"  Content Review Verify API v1.0.0 (rules + LLM + verify)")
    print(f"  Serving on http://{args.host}:{args.port}")
    print(f"  Docs:  http://{args.host}:{args.port}/docs")
    print(f"  Health: http://{args.host}:{args.port}/api/v1/health")
    print(f"{'='*60}\n")
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=True)


if __name__ == "__main__":
    main()
