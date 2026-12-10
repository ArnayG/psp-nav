"""Emory University landmark models (`type: model` in tools/campuses/emory.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only). The Quadrangle's
Italian Renaissance halls (Hornbostel, 1915-) are faced in pink-and-grey Georgia marble under red clay tile
hips, with arcaded loggias: the same build as Caltech's Mediterranean halls (tools/models/campus_caltech.py).
  marble_hall  a Quadrangle hall: marble walls, a red tile hip, round-arched loggia openings on its front.
"""
from models.campus_caltech import mission

MODELS = {"marble_hall": mission}
