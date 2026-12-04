"""Constants for the DiFluid integration."""

DOMAIN = "difluid"

CONF_KIND = "kind"
KIND_R2 = "r2"
KIND_SCALE = "scale"

# Where saved data goes, relative to the HA config dir.
DATA_DIR = "difluid"  # tds_log.csv, brews/*.json, brews/*.csv
WWW_DIR = "www/difluid"  # brews/*.svg, served at /local/difluid/...

# A TDS reading taken this long after a brew ends is attached to that brew.
LINK_TDS_WINDOW_S = 60 * 60

EVENT_TDS = "difluid_tds_measured"
EVENT_BREW = "difluid_brew_finished"
EVENT_ERROR = "difluid_error"

HISTORY_KEEP = 200  # entries kept in .storage for quick access
