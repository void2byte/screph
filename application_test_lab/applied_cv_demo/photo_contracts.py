"""Manually inspected photographic annotations, independent of CV outputs.

Coordinates are source-image pixels. Each contract is bound to exact photo bytes;
changing an asset requires fresh human inspection rather than reusing old labels.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PhotoContract:
    sha256: str
    roi: tuple[int, int, int, int]
    initial_params: dict
    changed_parameter: str
    changed_value: object
    patches: tuple = ()  # (name, (x,y,w,h), minimum_fraction, maximum_fraction)
    centers: tuple = ()  # source-image centers of each individually visible coin
    radii: tuple = ()  # independently estimated outer coin radii, source pixels
    clean_patches: tuple = ()  # names whose foreground must decrease after change


CONTRACTS = {
    "coins": PhotoContract(
        "0e64a2a2b9970f51d7c468cf6fa3cbefcecf33a49c8f6ed4d335f24211498fb5",
        (250, 20, 1000, 970),
        dict(dp=1.2, min_dist=140, param1=100, param2=25, min_radius=65, max_radius=130),
        "param2", 40,
        centers=((420,158),(769,150),(1109,152),(390,394),(768,384),(1113,392),
                 (388,631),(765,617),(1103,634),(415,860),(756,859),(1095,873)),
        radii=(119,99,109,94,85,112,109,102,118,86,95,102)),
    "color": PhotoContract(
        "ee2ce1282ffd9083842c79903153b077f3d575cacea8deea1f9d28467103014b",
        (60, 20, 1450, 830),
        dict(h_min=0,h_max=25,s_min=100,s_max=255,v_min=35,v_max=255,
             open_k=0,close_k=0,erode_k=0,dilate_k=0),
        "h_max", 8,
        patches=(("red_upper_left",(315,190,55,35),.85,1.),
                 ("red_upper_right",(1040,140,60,35),.85,1.),
                 ("red_middle_left",(135,455,50,40),.85,1.),
                 ("red_middle_center",(520,360,40,30),.85,1.),
                 ("red_middle_right",(930,440,45,35),.85,1.),
                 ("red_lower_center",(770,715,50,40),.85,1.),
                 ("orange_upper",(740,195,65,35),0.,.06),
                 ("orange_lower",(1160,660,55,40),0.,.06),
                 ("green_upper",(1340,270,50,35),0.,.03),
                 ("green_lower",(330,655,40,40),0.,.03)),
        clean_patches=("orange_upper","orange_lower")),
    "document": PhotoContract(
        "8544cae9c4cb24044b6b60f99410bddfc1071d1242a159b993327f1a2cf810b1",
        (180,100,720,720),
        dict(block_size=41,c_value=2,method="gaussian",invert=False,
             open_k=0,close_k=0,erode_k=0,dilate_k=0),
        "c_value", 8,
        patches=(("heading_print",(220,160,550,40),.40,.55),
                 ("body_print",(225,280,145,35),.23,.35),
                 ("upper_paper",(850,140,40,80),0.,.04),
                 ("lower_paper",(850,650,40,90),0.,.04)),
        clean_patches=("upper_paper","lower_paper")),
}


def photo_contract(asset):
    contract = CONTRACTS.get(asset.key)
    if contract is None:
        raise ValueError("Фотография ещё не имеет независимых ручных отметок: " + asset.key)
    if contract.sha256 != asset.provenance["sha256"]:
        raise ValueError("Ручные отметки относятся к другой фотографии")
    x, y, w, h = contract.roi
    if min(x, y) < 0 or min(w, h) <= 1 or x + w > asset.image.width() or y + h > asset.image.height():
        raise ValueError("Область ручной проверки выходит за фотографию")
    if contract.changed_parameter not in contract.initial_params:
        raise ValueError("Изменяемый параметр отсутствует в начальной конфигурации")
    return contract
