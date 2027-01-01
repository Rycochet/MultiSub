"""A small model from Argos Translate: a whole subtitle at once, which is many times faster than line by line.

Run by app.py as a child, so that closing it gives its memory on the card back. A line of JSON in, a line of JSON out."""
import json
import os
import re
import sys
import time


def sentences(text):
    """The model knows sentences, and leaves out parts of anything longer."""
    return [x for x in re.split(r'(?<=[.?!])\s+(?=\S)', text) if x]


def ending(text, made):
    """The model often forgets how a line ended, or ends one that goes on in the next."""
    want, got = (re.search(r'[.?!\u2026\u3002\uff1f\uff01]*$', x.rstrip('"\'\u201d ')).group() for x in (text, made))
    if not want and re.fullmatch('[.\u3002]', got):
        return made.rstrip()[:-1] if made.rstrip()[-1:] == got else made
    if (want.endswith(('?', '!')) or len(want) > 2) and not got and made and made[-1] not in '"\u201d':
        return made.rstrip(',\uff0c ') + want[-3:]
    return made


class Model:
    def __init__(self, folder):
        import ctranslate2
        import sentencepiece
        self.words = sentencepiece.SentencePieceProcessor(f'{folder}/sentencepiece.model')
        card = os.getenv('USE_GPU') != 'false' and ctranslate2.get_cuda_device_count() > 0
        self.model = ctranslate2.Translator(f'{folder}/model', device='cuda' if card else 'cpu', compute_type='float16' if card else 'int8',
                                            inter_threads=1, intra_threads=int(os.getenv('THREADS', '2')))
        print(f'translating on the {"card" if card else "processor"}', file=sys.stderr, flush=True)

    def translate(self, texts):
        parts = [sentences(t) for t in texts]
        # The settings Argos Translate uses, apart from the size of the batch
        done = iter(self.model.translate_batch([self.words.encode(s, out_type=str) for p in parts for s in p], beam_size=4,
                                               length_penalty=0.2, replace_unknowns=True, max_batch_size=64))
        lines = (' '.join(x for x in (''.join(next(done).hypotheses[0]).replace('\u2581', ' ').strip() for _ in p) if x) for p in parts)
        return [ending(t, x) for t, x in zip(texts, lines)]


def main(root):
    out, models = sys.stdout, {}
    sys.stdout = sys.stderr  # Nothing else may write between the answers
    for line in sys.stdin:
        began = time.time()
        try:
            asked = json.loads(line)
            to = asked['to']
            if to not in models:
                models[to] = Model(f'{root}/en-{to}')
            answer = {'lines': models[to].translate(asked['lines']), 'seconds': round(time.time() - began, 2)}
        except Exception as e:
            answer = {'error': f'{type(e).__name__}: {e}'}
        print(json.dumps(answer), file=out, flush=True)


if __name__ == '__main__':
    main(sys.argv[1])
