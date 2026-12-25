# CNC Runtime: Dependencies and Resource Provenance

The module code is part of Screph and is supplied under the license in `LICENSE`.
The source snapshot does not contain Python, Qt, OpenCV, NumPy or the native solver wheel.
They are installed into an environment explicitly chosen by the user according to
requirements.txt.

- PackingSolver **0.1.1184**: [repository](https://github.com/fontanf/packingsolver),
  [exact package](https://pypi.org/project/packingsolver/0.1.1184/). The metadata and the
  wheel LICENSE state MIT. The MIT wrapper does not certify the complete composition of
  statically included native libraries. Before distributing the binary, notices for its
  actual composition must be preserved; the wheel is absent from this snapshot.
- PySide6 / Qt: [Qt for Python terms](https://doc.qt.io/qtforpython-6/licenses.html).
  The choice of LGPL/GPL/commercial and the obligations depend on the actual delivery.
- NumPy: [license](https://numpy.org/doc/stable/license.html).
- OpenCV: [license](https://opencv.org/license/); separate binary builds of
  opencv-python have their own THIRD-PARTY-LICENSES.

The rasters of the table, workpiece and bright fasteners are synthetic illustration
resources. `assets/assets-manifest.json` and `assets/operator-three-fixture-layout.json` keep
their provenance and scene parameters. This is not a metrological capture of physical
equipment. The authored annotation is used as an independent test reference;
production recognition receives pixels.
