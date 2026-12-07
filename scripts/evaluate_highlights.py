"""Developer evaluation only; normal bot operation uses the web panel."""

import argparse
import json
from pathlib import Path

from volleycuts.scoring.evaluation import evaluate


def main():
    parser = argparse.ArgumentParser(
        description="Comparar intervalos autorizados/anotados, sem ler vídeos ou contatar Twitch"
    )
    parser.add_argument("annotations", type=Path)
    parser.add_argument("predictions", type=Path)
    args = parser.parse_args()
    try:
        annotations = json.loads(args.annotations.read_text(encoding="utf-8"))
        predictions = json.loads(args.predictions.read_text(encoding="utf-8"))
        if (
            not isinstance(annotations, list)
            or not isinstance(predictions, list)
            or len(annotations) + len(predictions) > 20000
        ):
            raise ValueError("invalid sample")
        print(json.dumps(evaluate(annotations, predictions), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(
            2,
            "Amostra inválida. Confira formato, sessões e intervalos; nenhum vídeo foi alterado.\n",
        )


if __name__ == "__main__":
    main()
