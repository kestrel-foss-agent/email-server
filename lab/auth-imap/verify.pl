#!/usr/bin/env perl
use strictures 2;
use JSON qw(decode_json);
use Overnet::Authority::Delegation;
my $request = decode_json(do { local $/; <STDIN> });
my $result  = Overnet::Authority::Delegation->verify_auth_event(%{$request});
die "sign-in denied\n" unless $result->{valid};
print "$result->{pubkey}\n";
