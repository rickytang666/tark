# terrain generation

## smoothing

mapbox terrain-rgb has noise from compression/quantization. apply gaussian smoothing:

```python
smoothed = gaussian_filter(elevation, sigma=1.5)
```

**sigma values:**
- `1.0`: light (leaves stair steps at zoom 14)
- `1.5`: used by `generator.py`, keeps about 90% of the height range at zoom 12
- `2.5`: medium (used for the test fixture)
- `5.0`: heavy, flattens real hills (keeps 60-75% of the height range at zoom 12)

measured: urban areas have 3-6m artifacts between adjacent pixels without smoothing.

## mesh generation

1. flip elevation data (`np.flipud`) to match coordinate system
2. create lat/lon grid with `np.linspace(south, north, rows)`
3. transform to local x/z coordinates via UTM
4. create vertices: `(x, elevation, z)`
5. triangulate grid into faces
6. generate UVs for texture mapping

## grid metadata

terrain mesh stores:
- `grid_dims`: (rows, cols) for building placement
- `bounds`: original lat/lon bbox
- `elevation`: flipped elevation array

buildings use this for O(1) elevation lookup.

## known issues

- mapbox data has bumps under buildings (not real terrain)
- unavoidable with free data sources
