# Housekeeping

A collection of scripts that keep my home server (a Raspberry Pi with a NAS) tidy.

| Script | What it does |
| --- | --- |
| [`file_rename.py`](file_rename.py) | Gives videos from an inbox clean names and sorts them into series and everything else |
| [`local_inbox.py`](local_inbox.py) | Does the same every minute for an inbox on the server itself |
| [`video_cleanup.py`](video_cleanup.py) | Finds broken videos and moves them to a quarantine folder |
| [`drive_manager.py`](drive_manager.py) | Deletes the oldest files of a folder until enough space is free |
| [`backup.sh`](backup.sh) | Writes a verified image of the system disk to the NAS |
| [`file_backup.py`](file_backup.py) | Packs single files and folders into a small archive on the NAS every day |
| [`health_check.py`](health_check.py) | Reports jobs that failed or did not run, and drives that are full or missing |

## Installation

### 1. Requirements

- Linux with Python 3.11 or newer. No Python packages are needed.
- FFmpeg for `video_cleanup.py`: `sudo apt install ffmpeg`
- A NAS that is mounted permanently, for example through `/etc/fstab`. Mount it with the `uid` and `gid` of your user, then the Python scripts run without root.

### 2. Get the scripts

```sh
git clone https://github.com/Zephalon/housekeeping.git ~/housekeeping
cd ~/housekeeping
```

### 3. Configure

```sh
cp config.example.toml config.toml
cp backup.conf.example backup.conf   # optional, only to change the defaults of backup.sh
```

Adjust the paths in `config.toml` and remove the sections of jobs you do not use. Neither file is tracked by Git, so updates leave them alone. A misspelled setting stops the job instead of being ignored.

### 4. Try it

`--dry-run` only shows what would happen:

```sh
python3 file_rename.py --dry-run
python3 local_inbox.py --dry-run
python3 video_cleanup.py --dry-run
python3 drive_manager.py --dry-run
python3 file_backup.py --dry-run
```

The first run of `video_cleanup.py` checks every video and can take hours. `backup.sh` has no dry run. Start it once by hand and watch it: `./backup.sh`

### 5. Schedule

Open your own crontab with `crontab -e` and add the lines from [`crontab.example`](crontab.example). Leave out jobs you do not use, also in `[health_check.max_age_hours]`.

`backup.sh` starts itself again with `sudo`. For cron this has to work without a password.

### Update

```sh
git pull
```

### Push from the server

To push changes from the server, give it a deploy key that is only valid for this repository:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/housekeeping -N "" -C "housekeeping"
git remote set-url origin git@github.com:Zephalon/housekeeping.git
git config core.sshCommand "ssh -i ~/.ssh/housekeeping -o IdentitiesOnly=yes"
cat ~/.ssh/housekeeping.pub
```

Add the printed line on GitHub under *Settings > Deploy keys* and tick *Allow write access*.

## The jobs

All jobs have this in common:

- A job that is still running is not started a second time.
- After every run a job writes `state/<job>.status.json`, for example for a dashboard: `{"state": "ok", "time": 1798096734, "message": "3 files moved, 0 skipped"}`
- A failed job exits with code 1. Details are in `state/cron.log` or, for the backup, in `state/backup.log`.

### file_rename.py

| Inbox | Result |
| --- | --- |
| `Watch.some_show.s1e2.1080p.mkv` | `Some Show S01E02.mkv` in `series` |
| `some.movie.2019.1080p.mkv` | `Some Movie 2019 (1080p).mkv` in `other` |

Existing files are never replaced. A series gets its own folder from the second episode on.

### local_inbox.py

Sorts like `file_rename.py`, but from a folder on the server. It only looks at the NAS when there is a finished video, so it can run every minute without keeping the drive awake. While a video is copied it has a hidden name on the NAS. Videos that already exist there end up in `duplicates`.

### video_cleanup.py

Remembers what it has checked and only looks at new and changed files. A file is only moved if several checks agree that it is broken. Videos that cannot be read because the NAS is down stay where they are. All findings are listed in `report`.

### drive_manager.py

**Deletes for good.** It removes the oldest files first and stops as soon as enough space is free. It does nothing if the drive is not mounted, if the folder is on another drive, or if the drive is smaller than the required space.

### backup.sh

Copies the disk up to the end of its last partition, compares some files in the image with the running system and only then removes old images. To restore, write the image to a disk of at least the same size, for example with Raspberry Pi Imager (*Use custom*).

### file_backup.py

For data that changes often, such as the paired devices of Zigbee2MQTT. Create the `target` folder on the NAS once by hand. The archives keep the full paths: stop the program, run `sudo tar -xzf <archive> -C /` and start it again.

### health_check.py

Reads the status files of the other jobs and checks the free space. `notify` runs a command of your choice if something changed, with the message as its last argument.

## Upgrading from the 2022 version

- Settings moved from the scripts to `config.toml`.
- `drive_manager.py` used to delete **all** files of the folder as soon as space ran short. Replace old copies. Deleting by age is now off by default (`max_age_days`).
- `file_rename.py` no longer replaces existing files, groups series into folders, handles episode numbers above 99 and only removes `Watch` from the start of a name.
- `video_cleanup.py`, `backup.sh`, `file_backup.py` and `health_check.py` are new.

## Tests

```sh
python3 -m unittest
```
