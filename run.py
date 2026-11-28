#!/usr/bin/env python3
"""啟動入口：python3 run.py"""
import uvicorn
from app.config import get_config

if __name__ == "__main__":
    cfg = get_config()
    uvicorn.run("app.main:app", host=cfg["server"]["host"], port=int(cfg["server"]["port"]),
                workers=1, log_level=cfg["logging"]["level"].lower(), access_log=False)
