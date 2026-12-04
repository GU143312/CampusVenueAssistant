"""Frozen paired design. Scenario strings are synthetic fixtures, never report fields."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "fa4a86fc2c7d297a884cd297c68d4d3fbf67c1b3"
TAG = "paired-hybrid-round3-freeze-v1"
MODEL = "deepseek-flash"
ORIGIN = "https://api.deepseek.com"
NOW = "2026-12-07T07:45:00+08:00"
PROJECTS = {"sdk": "subgroup_one_OpenAI_SDK", "langchain": "subgroup_two_LangChain"}
CASES = ("ambiguity", "revisions", "sockets", "commute", "split_net", "conflict", "cancellation")
ELIGIBLE_TURNS = dict(zip(CASES, (2, 2, 1, 0, 2, 1, 0), strict=True))


def schedule():
    for repeat in range(1, 4):
        for index, case in enumerate(CASES):
            routes = tuple(PROJECTS)
            if (index + repeat - 1) % 2:
                routes = routes[::-1]
            for route in routes:
                yield case, repeat, route
