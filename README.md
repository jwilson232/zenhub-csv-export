# ZenHub CSV Export

Exports issues from a ZenHub workspace to a Jira-compatible CSV

## Setup

```
pip install -r requirements.txt
cp .env.example .env
# add your token to .env
```

## Usage

List workspaces:
```
python zenhub_csv.py --list-workspaces
```

Export issues:
```
python zenhub_csv.py
```

CSV files are saved to the `exports/` folder

## Config

Set in `.env` or pass as flags:

- `ZENHUB_TOKEN` — API token from https://app.zenhub.com/settings/tokens
- `ZENHUB_WORKSPACE_ID` — workspace ID (get it from `--list-workspaces`)
