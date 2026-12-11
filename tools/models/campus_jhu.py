"""Johns Hopkins (Homewood) landmark models (`type: model` in tools/campuses/jhu.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  gilman   Gilman Hall (1915): a Georgian Revival red-brick range under grey slate, with a square brick tower
           over the entrance that turns into a white-painted clock stage, an arcaded belfry and a lantern with a
           short spire (the same build as Dartmouth's Baker Library tower, from tools/models/campus_dartmouth.py).
"""
from models.campus_dartmouth import baker

MODELS = {"gilman": baker}
