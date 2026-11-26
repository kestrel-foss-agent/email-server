ARG MAIL_IMAGE=overnet-inbound-mta:lab
FROM ${MAIL_IMAGE}
# Use the same Debian snapshot and Perl as the inbound integration.
RUN apt-get update && apt-get install -y --no-install-recommends thunderbird xvfb xauth libnss3-tools python3-cryptography \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -M mailissuer && useradd -M dovenull && useradd -M dovecot \
 && groupadd mailread && useradd -M -g mailread readeralice && useradd -M -g mailread readerbob \
 && useradd -m clientalice && useradd -m clientbob
RUN python3 -m venv --system-site-packages /lab/ui && /lab/ui/bin/pip install marionette_driver==3.5.0
RUN git init -q /opt/overnet && git -C /opt/overnet fetch -q --depth 1 https://github.com/overnet-project/overnet-perl.git 63c450f5d36582e260e73e931271a9b02e0c9197 \
 && git -C /opt/overnet checkout -q --detach FETCH_HEAD \
 && test "$(git -C /opt/overnet rev-parse HEAD)" = 63c450f5d36582e260e73e931271a9b02e0c9197 \
 && sh /opt/overnet/core-perl/maint/install-net-nostr.sh --notest \
 && cpanm --notest --installdeps /opt/overnet/core-perl
ENV PERL5LIB=/opt/overnet/core-perl/lib:/lab/syscall:/src/lib
COPY lab/auth-imap /src/lab/auth-imap
ENTRYPOINT ["/usr/bin/python3", "/src/lab/auth-imap/test-login.py"]
CMD []
