use strictures 2;

use Test2::V0;

my @workflows = sort glob '.github/workflows/*.yml';
ok scalar(@workflows), 'workflows are present';
for my $path (@workflows) {
    my $source = slurp($path);
    like $source,   qr/permissions:\s*\n\s+contents: read/, "$path has read-only token permissions";
    unlike $source, qr/pull_request_target/,                "$path never runs PR code with privileged triggers";
    my $markdown = $path eq '.github/workflows/markdown-lint.yml';
    if ($markdown) {
        like $source, qr{^    uses: overnet-project/spec/[.]github/workflows/markdown-lint[.]yml\@main$}m,
            'Markdown uses the shared first-party rule set';
    }
    my $tidy     = $path eq '.github/workflows/perl-tidy-check.yml';
    my $tidy_ref = 'overnet-project/overnet-perl/.github/workflows/perl-tidy.yml@main';
    if ($tidy) {
        like $source,   qr/^    uses: \Q$tidy_ref\E$/m,         'Perl formatting uses the shared first-party rule set';
        like $source,   qr/^  pull_request:\s*$/m,              'Perl formatting runs on every pull request';
        like $source,   qr/^  push:\n    branches: \[main\]$/m, 'Perl formatting runs on main pushes';
        unlike $source, qr/^\s+paths(?:-ignore)?:/m,            'Perl formatting applies to every tracked path';
    }
    my $perl             = $path eq '.github/workflows/perl-tests.yml';
    my %shared_perl_refs = map { $_ => 1 } qw(
        overnet-project/overnet-perl/.github/workflows/perl-author-style.yml@main
        overnet-project/overnet-perl/overnet-perl-style/configs/github-actions/pod-coverage@main
    );
    if ($perl) {
        for my $ref (sort keys %shared_perl_refs) {
            like $source, qr/^\s+uses: \Q$ref\E$/m, 'Perl quality runs the shared first-party checks';
        }
    }
    for my $line (split /\n/, $source) {
        next if $line !~ /\buses:\s*(\S+)/;
        next if $markdown && $1 eq 'overnet-project/spec/.github/workflows/markdown-lint.yml@main';
        next if $tidy     && $1 eq $tidy_ref;
        next if $perl     && $shared_perl_refs{$1};
        like $1, qr{\A[\w.-]+/[\w./-]+\@[a-f0-9]{40}\z}, "$path pins every external action by full SHA";
    }
    next if $markdown || $tidy;    # Standalone lint jobs do not need native mail prerequisites.
    like $source, qr/sudo apt-get install -y libgmp-dev/, "$path installs the native Blossom dependency prerequisite";
    like $source, qr{bash scripts/prepare-syscall-headers[.]sh}, "$path prepares actual platform syscall definitions";
    like $source, qr{PERL5LIB=.*overnet-syscall}, "$path exposes generated headers to mandatory orphan tests";
}
my $ci = slurp('.github/workflows/perl-tests.yml');
like $ci, qr/^  push:\s*\n  pull_request:/m, 'feature branch pushes run CI before a PR is opened';
like $ci, qr/perl: \['5[.]40', 'latest'\]/,  'minimum and current stable Perl are tested';
for my $gate (qw(test author coverage dist)) {
    like $ci, qr/\Qbash scripts\/check.sh $gate\E/, "$gate is required by CI";
}
like $ci, qr/image: postgres:17/,            'real PostgreSQL service is available to quality jobs';
like $ci, qr/OVERNET_REQUIRE_POSTGRES: '1'/, 'PostgreSQL tests may not skip in CI';
like $ci, qr/libpq-dev/,                     'native PostgreSQL driver prerequisite is installed';
my $checks = slurp('scripts/check.sh');
like $checks, qr/perl -e 'require Devel::Cover; require Devel::Cover::DB'/,
    'coverage dependency absence fails before template without starting instrumentation';
for my $floor ('STATEMENT=95', 'BRANCH=85', 'SUBROUTINE=100') {
    like $checks, qr/\QOVERNET_COVERAGE_MIN_$floor\E/, "coverage floor $floor is explicit";
}
like $checks, qr/--severity 1 --only lib/, 'lint explicitly inspects source independent of blib';
like $checks, qr/--single-policy Overnet::RequireTest2InTests t xt\/author/,
    'Test2 policy checks every application test';
like slurp('scripts/install-deps.sh'), qr{cpanm [.]\/vendor/overnet-perl-style}, 'custom policies are installed';
my $mutation = slurp('.github/workflows/mutation.yml');
unlike $mutation, qr/^  (?:push|pull_request):/m,       'mutation is manual-only';
like $checks,     qr/OVERNET_MUTATION_MAX_SURVIVORS=0/, 'mutation tolerates zero unreviewed survivors';

for my $script (glob 'scripts/*.sh') {
    is system('bash', '-n', $script), 0, "$script has valid shell syntax";
}

done_testing;

sub slurp {
    my ($path) = @_;
    open my $handle, '<', $path or die "$path: $!";
    local $/;
    my $text = <$handle>;
    close $handle or die "$path: $!";
    return $text;
}
