<?php
declare(strict_types=1);

// cPanel form handler for Slua Digital lead form

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    header('Location: form-error.html?reason=method');
    exit;
}

function clean(string $value): string
{
    $value = trim($value);
    $value = str_replace(["\r", "\n"], ' ', $value);
    return preg_replace('/\s+/', ' ', $value) ?? '';
}

// Honeypot: should remain empty
$website = clean((string)($_POST['website'] ?? ''));
if ($website !== '') {
    header('Location: thank-you.html?name=there');
    exit;
}

$name = clean((string)($_POST['name'] ?? ''));
$email = filter_var((string)($_POST['email'] ?? ''), FILTER_VALIDATE_EMAIL);
$company = clean((string)($_POST['company'] ?? ''));
$pain = trim((string)($_POST['pain'] ?? ''));

if ($name === '' || !$email || $company === '' || $pain === '') {
    header('Location: form-error.html?reason=invalid');
    exit;
}

$to = 'hello@sluadigital.ie';
$subject = 'New website lead - ' . $company;

$messageLines = [
    'New lead from sluadigital.ie',
    '',
    'Name: ' . $name,
    'Email: ' . $email,
    'Company: ' . $company,
    '',
    'Biggest time drain:',
    $pain,
    '',
    'Submitted at: ' . gmdate('Y-m-d H:i:s') . ' UTC',
    'IP: ' . ($_SERVER['REMOTE_ADDR'] ?? 'unknown'),
];
$message = implode("\n", $messageLines);

$headers = [
    'From: Slua Digital Website <hello@sluadigital.ie>',
    'Reply-To: ' . $name . ' <' . $email . '>',
    'Content-Type: text/plain; charset=UTF-8',
];

$ok = @mail($to, $subject, $message, implode("\r\n", $headers));

if ($ok) {
    header('Location: thank-you.html?name=' . rawurlencode($name));
    exit;
}

header('Location: form-error.html?reason=mail');
exit;
