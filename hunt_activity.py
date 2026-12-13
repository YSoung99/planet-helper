"""Read visual evidence of hunting independently of the EXP accounting."""
from dataclasses import dataclass
import re


SCAN_INTERVAL = 2.0
OBSERVATION_LIMIT = 8.0
# While EXP keeps rising the reward log only changes the status wording, so it is
# re-read at most this often then. The dialog header is still checked every scan.
REWARD_REFRESH = 10.0
REWARD = re.compile(r'(경험치|메소)를얻었습니다\(?\+([\d,]+)')


def reward_types(lines):
    found = set()
    for text, score in lines:
        if score < .80:
            continue
        match = REWARD.search(re.sub(r'\s+', '', text))
        if match and match[2].replace(',', '').isdigit():
            found.add(match[1])
    return frozenset(found)


@dataclass(frozen=True)
class Observation:
    rewards: frozenset
    interrupted: bool = False


def read(frame, cache=None, *, rewards=None):
    """Read one full game frame.

    ``cache`` (a dict owned by one caller) keeps the last OCR result for each
    crop. OCR is deterministic for identical pixels, so a byte-identical crop
    reuses that result instead of running recognition again.
    ``rewards``, when given, is reported instead of reading the reward log.
    """
    import hashlib
    import numpy as np
    import map_name

    def recognized(name, image, detect):
        digest = hashlib.blake2b(image.tobytes(), digest_size=16).digest()
        key = (image.mode, image.size, digest)
        if cache is not None:
            bucket = cache.get(name)
            if isinstance(bucket, dict):
                if key in bucket:
                    lines = bucket.pop(key)
                    bucket[key] = lines
                    return lines
            elif bucket is not None and bucket[0] == key:
                return bucket[1]
        lines = map_name.recognize_lines(image, detect=detect)
        if cache is not None:
            bucket = cache.get(name)
            if not isinstance(bucket, dict):
                bucket = {}
                cache[name] = bucket
            bucket[key] = lines
            while len(bucket) > 8:
                bucket.pop(next(iter(bucket)))
        return lines

    width, height = frame.size
    header_crop = frame.crop((round(width*.43), round(height*.208),
                              round(width*.57), round(height*.253)))
    header = np.asarray(header_crop if header_crop.mode == 'RGB' else header_crop.convert('RGB'))
    # The dialog has a flat dark header with light text. Most frames can skip OCR here.
    edges = header[:, [0, -1], :]
    if edges.std() < 6 and 32 <= edges.mean() <= 64:
        from PIL import Image
        title = Image.fromarray(header).resize((272, 50))
        for text, score in recognized('header', title, False):
            if score >= .85 and '투명도형찾기' in re.sub(r'\s+', '', text):
                return Observation(frozenset(), interrupted=True)

    if rewards is not None:
        return Observation(frozenset(rewards))
    crop = frame.crop((round(width*.715), round(height*.67), width, round(height*.88)))
    if crop.height > 180:
        from PIL import Image
        scale = 160 / crop.height
        crop = crop.resize((max(1, round(crop.width * scale)), 160), Image.Resampling.BILINEAR)
    return Observation(reward_types(recognized('rewards', crop, True)))


@dataclass
class Activity:
    generation: int = -1
    observed: float = float('-inf')
    gained: float = float('-inf')
    observation: Observation | None = None

    def update(self, generation, stamp, observation=None, *, gained=False):
        if generation != self.generation:
            self.generation = generation
            self.gained = self.observed = float('-inf')
            self.observation = None
        if observation is not None:
            self.observed, self.observation = stamp, observation
            if observation.interrupted and self.gained <= stamp:
                self.gained = float('-inf')
            return
        if gained:
            self.gained = stamp

    def text(self, generation, now):
        if self.generation != generation or now - self.observed > OBSERVATION_LIMIT:
            return '사냥 신호 확인 중'
        if self.observation.interrupted:
            return '사냥 중단 · 게임 확인창'
        if now - self.gained <= OBSERVATION_LIMIT:
            return ('사냥 중 · 경험치 문구와 증가 확인' if '경험치' in self.observation.rewards
                    else '사냥 중 · 경험치 증가')
        if '경험치' in self.observation.rewards:
            return '경험치 획득 문구 · 증가 확인 대기'
        if '메소' in self.observation.rewards:
            return '메소 획득 문구 · 사냥 여부 확인 중'
        return '획득 대기 · 사냥 여부 확인 중'
