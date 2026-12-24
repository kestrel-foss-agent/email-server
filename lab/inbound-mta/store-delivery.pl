#!/usr/bin/env perl
# SPDX-License-Identifier: GPL-3.0-only
use v5.40;
use FindBin qw($RealBin);
use lib "$RealBin/../../lib";
use Overnet::Adapter::Postfix;
use Overnet::Mail::Store;

sub receive ($config, $metadata, $raw) {
    my $store;
    if (($config->{engine} // '') eq 'sqlite') {
        $store = Overnet::Mail::Store->new(path => $config->{path}, max_message_bytes => 65536);
    } elsif (($config->{engine} // '') eq 'postgres') {
        require DBI;
        require Overnet::Mail::Store::Postgres;
        my $dbh = DBI->connect($config->{dsn}, q{}, q{}, {RaiseError => 1, PrintError => 0});
        die "schema\n" if $config->{schema} !~ /\A[a-z][a-z0-9_]{0,62}\z/;
        $dbh->do('SET search_path TO ' . $dbh->quote_identifier($config->{schema}));
        $store = Overnet::Mail::Store::Postgres->new(dbh => $dbh, max_message_bytes => 65536);
    } else {
        die "engine\n";
    }
    return $store->receive_delivery(%$metadata, message => Overnet::Mail::RawMessage->new(raw_bytes => $raw),);
}

exit Overnet::Adapter::Postfix->run_pipe(
    args    => \@ARGV,
    input   => \*STDIN,
    output  => \*STDOUT,
    receive => \&receive,
);
