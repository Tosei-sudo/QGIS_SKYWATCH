"""The lanes compare.py runs: `<what>:<world>:<answer>` (drive.py)."""

DOCKS = ("SatObsImageCatalog", "SatObsImagingPlan", "SatObsRequests", "SatObsPlanFiles", "SatObsSchedule", "SatObsPlaceSchedule",
         "SatObsSatellitePass", "SatObsSight", "SatObsCloud", "SatObsObservations", "SatObsTaxonomy", "SatObsNotices", "SatObsInterests",
         "SatObsEnhance", "SatObsShadowHeight", "SatObsSpectral", "SatObsSarSim", "SatObsMoving", "SatObsDashboard", "SatObsEvents",
         "SatObsReferences", "SatObsBuildings", "SatObsOrganizations", "SatObsAnalysis", "SatObsDataChat", "SatObsTickets")

LANES = [
    "start:esri:accept",
    *(f"menus{n}:esri:{answer}" for answer in ("accept", "reject") for n in (1, 2, 3)),
    "tools:esri:accept",
    "records:esri:accept",
    "records:none:accept",
    *(f"{dock}:esri:accept" for dock in DOCKS),
    "SatObsObservations:none:accept",
    "SatObsObservations:esri:reject",
    "SatObsRequests:esri:reject",
]
