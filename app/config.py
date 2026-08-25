import os
import yaml


def load_config():
    with open("config/sentinel.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    config["project"]["id"] = os.environ["GOOGLE_CLOUD_PROJECT"]

    return config
