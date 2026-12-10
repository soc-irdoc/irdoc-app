#!/bin/bash
# entrypoint.sh certs | openldap | ad
# /certs holds a private CA and one server certificate per directory.
set -euo pipefail

certs() {
  cd /certs
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=IRDoc test CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
    -keyout ca.key -out ca.pem 2>/dev/null
  for name in openldap ad; do
    openssl req -newkey rsa:2048 -nodes -subj "/CN=$name" -keyout "$name.key" -out "$name.csr" 2>/dev/null
    printf 'subjectAltName=DNS:localhost,DNS:irdoc-test-%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$name" > ext
    openssl x509 -req -in "$name.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -days 3650 -extfile ext -out "$name.pem" 2>/dev/null
  done
  chmod 644 ./*
}

openldap() {
  mkdir -p /srv/ldap/db
  cp /certs/openldap.* /certs/ca.pem /srv/ldap/
  cat > /srv/ldap/slapd.conf <<'CONF'
include /etc/ldap/schema/core.schema
include /etc/ldap/schema/cosine.schema
include /etc/ldap/schema/inetorgperson.schema
modulepath /usr/lib/ldap
moduleload back_mdb
TLSCACertificateFile /srv/ldap/ca.pem
TLSCertificateFile /srv/ldap/openldap.pem
TLSCertificateKeyFile /srv/ldap/openldap.key
# Like many real servers: a bind without a password "works"
allow bind_anon_cred bind_anon_dn
database mdb
suffix "dc=corp,dc=test"
rootdn "cn=admin,dc=corp,dc=test"
directory /srv/ldap/db
access to attrs=userPassword by anonymous auth by * none
access to * by dn.exact="cn=svc,dc=corp,dc=test" read by * none
CONF
  cat > /srv/ldap/data.ldif <<'LDIF'
dn: dc=corp,dc=test
objectClass: dcObject
objectClass: organization
o: Corp
dc: corp

dn: cn=svc,dc=corp,dc=test
objectClass: organizationalRole
objectClass: simpleSecurityObject
cn: svc
userPassword: Passw0rd!svc

dn: ou=people,dc=corp,dc=test
objectClass: organizationalUnit
ou: people

dn: ou=groups,dc=corp,dc=test
objectClass: organizationalUnit
ou: groups

dn: uid=ada,ou=people,dc=corp,dc=test
objectClass: inetOrgPerson
uid: ada
cn: Ada Lovelace
sn: Lovelace
displayName: Ada Lovelace
mail: Ada@corp.test
userPassword: Passw0rd!ada

dn: cn=Smith\, Bob (Ops),ou=people,dc=corp,dc=test
objectClass: inetOrgPerson
uid: bob
cn: Smith, Bob (Ops)
sn: Smith
displayName: Bob Smith
mail: bob@corp.test
userPassword: Passw0rd!bob

dn: uid=eve,ou=people,dc=corp,dc=test
objectClass: inetOrgPerson
uid: eve
cn: Eve
sn: Eve
mail: eve@corp.test
userPassword: Passw0rd!eve

dn: uid=nomail,ou=people,dc=corp,dc=test
objectClass: inetOrgPerson
uid: nomail
cn: No Mail
sn: Mail
userPassword: Passw0rd!nomail

dn: cn=SOC Analysts,ou=groups,dc=corp,dc=test
objectClass: groupOfNames
cn: SOC Analysts
member: uid=ada,ou=people,dc=corp,dc=test
member: cn=Smith\, Bob (Ops),ou=people,dc=corp,dc=test
member: uid=nomail,ou=people,dc=corp,dc=test

dn: cn=SOC All,ou=groups,dc=corp,dc=test
objectClass: groupOfNames
cn: SOC All
member: cn=SOC Analysts,ou=groups,dc=corp,dc=test
member: cn=SOC Loop,ou=groups,dc=corp,dc=test

dn: cn=SOC Loop,ou=groups,dc=corp,dc=test
objectClass: groupOfNames
cn: SOC Loop
member: cn=SOC All,ou=groups,dc=corp,dc=test
LDIF
  slapadd -f /srv/ldap/slapd.conf -l /srv/ldap/data.ldif
  exec slapd -f /srv/ldap/slapd.conf -h "ldap://0.0.0.0/ ldaps://0.0.0.0/" -d 0
}

ad() {
  rm -f /etc/samba/smb.conf
  samba-tool domain provision --realm=CORP.TEST --domain=CORP --adminpass='Passw0rd!adm' --server-role=dc \
    --dns-backend=SAMBA_INTERNAL --host-name=dc1 \
    --option="vfs objects=dfs_samba4 acl_xattr xattr_tdb" >/dev/null 2>&1
  mkdir -p /srv/tls
  cp /certs/ad.* /certs/ca.pem /srv/tls/
  chmod 600 /srv/tls/ad.key
  sed -i '/\[global\]/a tls enabled = yes\ntls keyfile = /srv/tls/ad.key\ntls certfile = /srv/tls/ad.pem\ntls cafile = /srv/tls/ca.pem' \
    /etc/samba/smb.conf
  samba-tool user create svc 'Passw0rd!svc'
  samba-tool user create ada 'Passw0rd!ada' --given-name=Ada --surname=Lovelace --mail-address=Ada@corp.test
  samba-tool user create bob 'Passw0rd!bob' --given-name='Bob (Ops)' --surname=Smith --mail-address=bob@corp.test
  samba-tool user create eve 'Passw0rd!eve' --mail-address=eve@corp.test
  samba-tool user create off 'Passw0rd!off' --mail-address=off@corp.test
  samba-tool user disable off
  samba-tool user create expired 'Passw0rd!expired' --mail-address=expired@corp.test --must-change-at-next-login
  for group in "SOC Analysts" "SOC All" "SOC Loop"; do samba-tool group add "$group"; done
  samba-tool group addmembers "SOC Analysts" ada,bob,off,expired
  samba-tool group addmembers "SOC All" "SOC Analysts,SOC Loop"
  samba-tool group addmembers "SOC Loop" "SOC All"
  exec samba -i --debug-stdout
}

"$1"
