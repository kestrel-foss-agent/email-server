#!/usr/bin/env perl
use v5.40;
use FindBin                           qw($Bin);
use Overnet::Adapter::Postfix::Intake ();
exit Overnet::Adapter::Postfix::Intake::main(backend => [$^X, "$Bin/store-delivery.pl"],);
