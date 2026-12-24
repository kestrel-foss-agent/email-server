#!/usr/bin/env perl
# Synthetic, client-side host. Both endpoints are inherited from the test launcher.
use strictures 2;
use IO::Socket;
use Overnet::Auth::Agent;
use Overnet::Auth::Server;
use Overnet::Core::Nostr;
my ($mode, $key_path, $scope, $fd) = @ARGV;
if ($mode eq 'init') {
    umask 0077;
    my $key = Overnet::Core::Nostr->generate_key;
    $key->save_privkey($key_path);
    print $key->pubkey_hex;
    exit;
}
die "private approval terminal required\n" unless $mode eq 'serve' && -t STDIN && -t STDOUT;
my $program  = 'overnet.mail.enroll';
my $pubkey   = Overnet::Core::Nostr->load_key(privkey => $key_path)->pubkey_hex;
my $identity = {
    identity_id     => 'default',
    backend_type    => 'direct_secret',
    backend_config  => {secret => $key_path},
    public_identity => {scheme => 'nostr.pubkey', value => $pubkey}
};
my $policy = {
    identity_id => 'default',
    program_id  => $program,
    locators    => [$scope],
    scope       => $scope,
    action      => 'session.authenticate'
};
print "Allow $program to sign in as $pubkey to $scope for a five-minute read-only mail certificate? [yes/no]\n";
my $answer = <STDIN> // '';
chomp $answer;
my $agent  = Overnet::Auth::Agent->new(identities => [$identity], policies => $answer eq 'yes' ? [$policy] : []);
my $socket = IO::Socket->new_from_fd($fd, '+<') or die "agent channel\n";
Overnet::Auth::Server->new(agent => $agent, caller_resolver => sub { return {program_id => $program} })
    ->serve_socket($socket);
