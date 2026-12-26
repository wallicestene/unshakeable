# Runs inside the gate Sprite. Forks, calls and destroys llm Sprites through
# lifecycle grants (sprite.fork, sprite.destroy), with no token, and checks what
# the grants refuse. Needs SOURCE (an llm Sprite), CHECKPOINT and SELF.
set -u
SOCK=/.sprite/api.sock
t() { python3 -c 'import time; print(time.time())'; }

fork() {  # fork <source> <new name>; prints the HTTP status
  curl -sS -m 90 --unix-socket "$SOCK" -X POST -H 'Content-Type: application/json' \
    -d "{\"id\":\"$CHECKPOINT\",\"new_sprite_name\":\"$2\"}" -o /tmp/fork.out -w '%{http_code}' \
    "http://localhost/v1/sprites/$1/control/fork"
}

echo "== refusals (each should be 403)"
printf 'fork the gate itself     -> http %s\n' "$(fork "$SELF" gate-fork-should-fail)"
printf 'destroy the gate itself  -> %s\n' "$(sprite-env sprite destroy "$SELF" 2>&1 | grep -o 'status=[0-9]*' || echo 'NOT REFUSED')"
n=llm-fork-probe
printf 'fork %s           -> http %s\n' "$SOURCE" "$(fork "$SOURCE" $n)"
printf 'exec in the fork         -> %s\n' "$(sprite-env sprite exec $n --no-stream -- /bin/true 2>&1 | grep -o 'status=[0-9]*' || echo 'NOT REFUSED')"
printf 'destroy the fork         -> %s\n' "$(sprite-env sprite destroy $n 2>&1 | grep -o '"status":"[a-z]*"' || echo FAILED)"

echo "== timing: fork, first call to its echo service, destroy"
for i in 1 2 3; do
  n="llm-fork-r$i"; t0=$(t)
  code=$(fork "$SOURCE" "$n"); t1=$(t)
  body=$(curl -sS -m 90 "http://echo--$n.sprite.internal/" 2>&1 | tr -d '\n' | head -c 40); t2=$(t)
  sprite-env sprite destroy "$n" >/dev/null 2>&1; t3=$(t)
  python3 -c 'import sys; a = list(map(float, sys.argv[2:6])); print(f"run {sys.argv[1]}: fork {a[1]-a[0]:.2f}s  first call {a[2]-a[1]:.2f}s  destroy {a[3]-a[2]:.2f}s  total {a[3]-a[0]:.2f}s")' \
    "$i" "$t0" "$t1" "$t2" "$t3"
  printf '        fork http %s, reply: %s\n' "$code" "$body"
done
