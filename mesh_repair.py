"""Inspect open boundaries and optionally add small local patches in STL units (mm)."""
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import trimesh
from scipy.spatial.distance import pdist

MAX_LOOP_EDGES = 64
MAX_REPAIR_MM = 20
DEFAULT_REPAIR_MM = 2


@dataclass(frozen=True)
class Boundary:
    edges: int
    span_mm: float | None
    action: str


def _rings(edges):
    """Group connected boundary edges. Only simple, directed cycles can be filled."""
    adjacent = defaultdict(list)
    for i, (a, b) in enumerate(edges):
        adjacent[a].append(i)
        adjacent[b].append(i)
    remaining = set(range(len(edges)))
    for first in range(len(edges)):
        if first not in remaining:
            continue
        group = []
        stack = [edges[first, 0]]
        while stack:
            for i in adjacent.pop(stack.pop(), []):
                if i in remaining:
                    remaining.remove(i)
                    group.append(i)
                    stack.extend(edges[i])
        outgoing = {edges[i, 0]: i for i in group}
        if len(outgoing) != len(group) or set(outgoing) != set(edges[group, 1]):
            yield group, False
            continue
        ring = [first]
        while len(ring) < len(group):
            ring.append(outgoing[edges[ring[-1], 1]])
        yield ring, True


def _patch_problem(points, span, neighbor_normals):
    # In projection, each spoke must turn in the same direction and make
    # exactly one revolution. This excludes folded, crossing and reentrant fans.
    offsets = points - points.mean(axis=0)
    basis = np.linalg.svd(offsets, full_matrices=False)[2]
    x, y, depth = (offsets @ basis.T).T
    if np.abs(depth).max() > 0.05 * span:
        return "not planar"
    nx, ny = np.roll(x, -1), np.roll(y, -1)
    cross = x * ny - y * nx
    if np.any(cross * np.sign(cross[0]) <= 1e-8 * span ** 2):
        return "folded boundary"
    turn = np.arctan2(cross, x * nx + y * ny).sum()
    if not np.isclose(abs(turn), 2 * np.pi):
        return "crossing boundary"
    # Reverse the boundary direction. Reject patches folding back over a face.
    normals = np.cross(np.roll(offsets, -1, axis=0), offsets)
    if np.any(np.sum(normals * neighbor_normals, axis=1) <= 0):
        return "sharp fold"
    return None


def _overlaps(triangle, others):
    """Separating axis test against nearby triangles, including coplanar faces."""
    a = np.roll(triangle, -1, axis=0) - triangle
    b = np.roll(others, -1, axis=1) - others
    normal = np.cross(a[0], a[1])
    normals = np.cross(b[:, 0], b[:, 1])
    # Face normals, pairs of edges and in-plane edge normals.
    pairs = np.cross(a[:, None], b[:, None, :]).reshape(len(others), 9, 3)
    common = np.vstack((normal, np.cross(normal, a)))
    axes = np.concatenate((pairs, normals[:, None], np.cross(normals[:, None], b),
                           np.broadcast_to(common, (len(others), 4, 3))), axis=1)
    left = axes @ triangle.T
    right = axes @ others.transpose(0, 2, 1)
    separated = (left.max(axis=2) < right.min(axis=2)) | (right.max(axis=2) < left.min(axis=2))
    return bool(np.any(~separated.any(axis=1)))


def _obstructed(points, ids, mesh, bounds):
    # A watertight result can still intersect a separate part passing through a gap.
    low, high = bounds
    nearby = np.flatnonzero(((high >= points.min(axis=0)) & (low <= points.max(axis=0))).all(axis=1))
    nearby = nearby[~np.isin(mesh.faces[nearby], ids).any(axis=1)]
    if not len(nearby):
        return False
    others = mesh.triangles[nearby]
    if len(points) == 3:
        return _overlaps(points, others)
    center = points.mean(axis=0).astype(np.float32)
    return any(_overlaps(np.array([a, b, center]), others)
               for a, b in zip(points, np.roll(points, -1, axis=0)))


def inspect_boundaries(mesh, limit_mm=None):
    """Return a mesh and one decision per connected boundary. Never move existing vertices."""
    incidence = np.bincount(mesh.edges_unique_inverse)
    mask = incidence[mesh.edges_unique_inverse] == 1
    edges = mesh.edges[mask]
    if not len(edges):
        return mesh, []
    neighbors = mesh.edges_face[mask]
    unsafe = np.any(incidence > 2) or not mesh.is_winding_consistent
    centers, faces, decisions = [], [], []
    bounds = None
    for ring, simple in _rings(edges):
        count = len(ring)
        if not simple or not 3 <= count <= MAX_LOOP_EDGES:
            decisions.append(Boundary(count, None, "complex boundary"))
            continue

        ids = edges[ring, 0]
        points = mesh.vertices[ids]
        span = float(pdist(points).max())
        if limit_mm is None:
            action = "repair off"
        elif span > limit_mm:
            action = "over limit"
        elif unsafe:
            action = "non-manifold or inconsistent mesh"
        else:
            action = _patch_problem(points, span, mesh.face_normals[neighbors[ring]])
            if not action:
                if bounds is None:
                    bounds = (mesh.triangles.min(axis=1), mesh.triangles.max(axis=1))
                action = "obstructed" if _obstructed(points, ids, mesh, bounds) else "filled"
        if action == "filled":
            if count == 3:
                faces.append(ids[::-1])
            else:
                center = len(mesh.vertices) + len(centers)
                centers.append(points.mean(axis=0))
                faces.extend((b, a, center) for a, b in edges[ring])
        decisions.append(Boundary(count, span, action))

    if not faces:
        return mesh, decisions
    vertices = np.vstack((mesh.vertices, centers)) if centers else mesh.vertices
    patched = trimesh.Trimesh(vertices=vertices, faces=np.vstack((mesh.faces, faces)), process=False)
    return patched, decisions
