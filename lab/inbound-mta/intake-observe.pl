#!/usr/bin/env perl
# Test evidence only. The real intake independently validates and delivers.
use v5.40;
use Digest::SHA                       qw(sha256_hex);
use JSON::PP                          qw(encode_json);
use Overnet::Adapter::Postfix::Intake ();
binmode STDIN;
my $raw = do { local $/; <STDIN> };
my ($token, $bytes) = Overnet::Adapter::Postfix::Intake::queue_boundary($raw);
print encode_json({token => $token, message_sha256 => sha256_hex($bytes)});
