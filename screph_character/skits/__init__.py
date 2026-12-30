"""Comic performances of the character beside an object of the picture. One module holds one skit."""
from .fishing import Fishing
from .hammer import Hammer
from .juggle import Juggle
from .juggle_words import JuggleWords
from .letters import Letters
from .measure_tape import MeasureTape
from .net import Net
from .photo import Photo
from .progress import Progress
from .rabbit_hole import RabbitHole
from .ski import Ski
from .stamp import Stamp
from .swim import Swim
from .tumbleweed import Tumbleweed
from .tune import Tune
from .vacuum import Vacuum

SKITS = {skit.name: skit for skit in (
    Swim(), RabbitHole(), JuggleWords(), Ski(), Tumbleweed(),
    Hammer(), Fishing(), Progress(), Letters(), Stamp(), Net(), Photo(), Vacuum(), MeasureTape(), Juggle(), Tune(),
)}

__all__ = ["SKITS"]
