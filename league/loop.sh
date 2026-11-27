#!/usr/bin/env bash
# Keeps checking for new commits every poll_interval_seconds for poll_minutes,
# scoring and publishing as it goes. GitHub starts a new run every 5 minutes;
# while one is looping the next one waits, so there's always one checking.
set -u
url="https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git"
git config user.name "league-bot"
git config user.email "league-bot@users.noreply.github.com"

read -r minutes interval < <(python - <<'EOF'
import json
c = json.load(open("league/config.json"))
print(int(c.get("poll_minutes", 0)), int(c.get("poll_interval_seconds", 60)))
EOF
)
end=$(( $(date +%s) + minutes * 60 ))

while true; do
  git pull -q --rebase "$url" "$BRANCH" || echo "pull failed, using local copy"
  python league/score_all.py ${SCORE_ARGS:-} || echo "scoring run failed"
  git add -A docs league
  if ! git diff --cached --quiet; then
    git commit -q -m "Update leaderboard"
    for i in 1 2 3; do
      if git pull -q --rebase "$url" "$BRANCH" && git push -q "$url" "HEAD:${BRANCH}"; then
        echo "published"
        break
      fi
      sleep 5
    done
  fi
  if [ "$(date +%s)" -ge "$end" ]; then
    break
  fi
  sleep "$interval"
done
