#!/usr/bin/env perl
use strictures 2;
use IO::Socket;
use JSON qw(encode_json);
use Overnet::Auth::Exchange;
use Overnet::Auth::Client;
my ($scope, $challenge, $fd) = @ARGV;
my $client =
    defined($fd)
    ? Overnet::Auth::Client->new(
    socket_factory => sub { IO::Socket->new_from_fd($fd, '+<') or die "agent channel\n" },
    endpoint       => 'inherited'
    )
    : Overnet::Auth::Client->new;
my $request = Overnet::Auth::Exchange->authentication_request(scope => $scope, challenge => $challenge);
my $reply   = $client->sessions_authorize(
    %{$request},
    program_id  => 'overnet.mail.enroll',
    identity_id => 'default',
    service     => {locators => [$scope]}
);
die "agent declined sign-in\n" unless $reply->{ok};
print encode_json($reply->{result}{artifacts}[0]{value});
