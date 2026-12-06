# Source this helper from a lab script. Resolve a checkout, not a network source.
# The sibling checkout is the default; CI can supply an exact checked-out ref.
adapter_dir=${OVERNET_POSTFIX_ADAPTER_DIR:-"$PWD/../overnet-perl/adapter-postfix-perl"}
if [[ ! -f $adapter_dir/lib/Overnet/Adapter/Postfix/Intake.pm ||
      ! -f $adapter_dir/lib/Overnet/Adapter/Postfix.pm ]]; then
  echo 'Set OVERNET_POSTFIX_ADAPTER_DIR to the adapter-postfix-perl checkout directory.' >&2
  return 1
fi
adapter_dir=$(cd "$adapter_dir" && pwd)
