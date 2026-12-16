import yaml, functools, pathlib
@functools.lru_cache
def load_thresholds():
    return yaml.safe_load((pathlib.Path(__file__).parents[2] / "config" / "thresholds.yaml").read_text())
