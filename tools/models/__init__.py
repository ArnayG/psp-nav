"""Procedural low-poly landmark and prop models for 3D zones (original work, no external assets).

Every builder returns a zone_common.Mesh in *local* model coordinates: metres, +y up, the model's
front facing local -z (north at yaw 0). build_zone.py places them with Mesh.transformed().
"""
