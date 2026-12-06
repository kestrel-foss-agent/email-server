# Source this helper from a lab script. Resolve a checkout, not a network source.
dovecot_adapter_dir=${OVERNET_DOVECOT_ADAPTER_DIR:-"$PWD/../overnet-perl/adapter-dovecot"}
if [[ ! -f $dovecot_adapter_dir/build-plugin.sh ||
      ! -f $dovecot_adapter_dir/bootstrap-dovecot.sh ||
      ! -f $dovecot_adapter_dir/bridge-io.c ||
      ! -f $dovecot_adapter_dir/bridge-io.h ]]; then
  echo 'Set OVERNET_DOVECOT_ADAPTER_DIR to the adapter-dovecot checkout directory.' >&2
  return 1
fi
dovecot_adapter_dir=$(cd "$dovecot_adapter_dir" && pwd)
