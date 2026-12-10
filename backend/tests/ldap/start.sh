#!/bin/bash
# Start the test directories and print the settings the tests need.
#
#   eval "$(bash backend/tests/ldap/start.sh)" && cd backend && pytest tests/integration/test_ldap_directory.py
#
# Both run until: docker rm -f irdoc-test-openldap irdoc-test-ad
# LDAP_TEST_NETWORK: attach them to this Docker network, for tests that run in a
# container there. They are then reached by container name.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export MSYS_NO_PATHCONV=1
image=irdoc-test-ldap
certs=irdoc-test-ldap-certs
docker build -q -t "$image" . >&2
docker rm -f irdoc-test-openldap irdoc-test-ad >/dev/null 2>&1 || true
docker volume rm "$certs" >/dev/null 2>&1 || true
docker run --rm -v "$certs:/certs" "$image" certs >&2

if [ -n "${LDAP_TEST_NETWORK:-}" ]; then
  openldap=(--network "$LDAP_TEST_NETWORK") ad=(--network "$LDAP_TEST_NETWORK")
  echo "export LDAP_TEST_OPENLDAP=irdoc-test-openldap:636:389 LDAP_TEST_AD=irdoc-test-ad:636:389"
else
  openldap=(-p 127.0.0.1:10636:636 -p 127.0.0.1:10389:389) ad=(-p 127.0.0.1:20636:636 -p 127.0.0.1:20389:389)
  echo "export LDAP_TEST_OPENLDAP=localhost:10636:10389 LDAP_TEST_AD=localhost:20636:20389"
fi
docker run -d --name irdoc-test-openldap -v "$certs:/certs:ro" "${openldap[@]}" "$image" openldap >&2
# Samba stores Windows permissions in attributes only a privileged process may write
docker run -d --name irdoc-test-ad --hostname dc1.corp.test --cap-add SYS_ADMIN -v "$certs:/certs:ro" "${ad[@]}" "$image" ad >&2

for name in irdoc-test-openldap irdoc-test-ad; do
  for _ in $(seq 60); do
    if docker exec -e LDAPTLS_REQCERT=never "$name" ldapsearch -x -H ldaps://localhost -s base -b "" >/dev/null 2>&1; then
      continue 2
    fi
    sleep 2
  done
  echo "$name did not start:" >&2
  docker logs --tail 30 "$name" >&2
  exit 1
done
echo "export LDAP_TEST_CA='$(docker exec irdoc-test-openldap cat /certs/ca.pem)'"
