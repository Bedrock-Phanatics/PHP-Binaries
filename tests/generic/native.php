<?php

declare(strict_types=1);

function nativeCheck(bool $condition, string $message): void{
	if(!$condition){
		throw new RuntimeException($message);
	}
}

nativeCheck(PHP_INT_SIZE === 8 && PHP_ZTS, '64-bit ZTS PHP is required');
$versions = ['bedwire' => ['0.5.0', '0.6.0'], 'qmath' => ['0.3.1', '0.4.0'], 'toml' => ['0.2.0', '0.3.0']];
if(PHP_OS_FAMILY === 'Linux'){
	$versions['zigritedb'] = ['0.3.0', '0.4.0'];
	$versions['iris'] = ['0.1.0', '0.2.0'];
}
foreach($versions as $extension => [$min, $max]){
	$version = phpversion($extension);
	nativeCheck($version !== false && version_compare($version, $min, '>=') && version_compare($version, $max, '<'), "$extension version mismatch");
}

if(PHP_OS_FAMILY === 'Linux'){
	nativeCheck(Zigrite\World::isSupported(), 'ZigriteDB storage is unsupported');
	$directory = sys_get_temp_dir() . '/native-zigrite-' . getmypid();
	mkdir($directory);
	try{
		$world = new Zigrite\World($directory, ['skip_unchanged' => true]);
		$world->writeChunk(0, -3, 7, [',' => "\x28", "/\xfc" => 'subchunk']);
		$world->writeChunk(0, -3, 7, [',' => "\x28", "/\xfc" => 'subchunk', '2' => null]);
		$world->close();
		$world = new Zigrite\World($directory, ['skip_unchanged' => true]);
		$records = $world->getChunk(0, -3, 7) ?? [];
		ksort($records);
		nativeCheck($records === [',' => "\x28", "/\xfc" => 'subchunk'] && $world->listChunks(0) === [[-3, 7]], 'ZigriteDB round trip failed');
		$world->close();
		Zigrite\World::exportBedrock($directory, "$directory-leveldb");
		nativeCheck(Zigrite\World::importBedrock("$directory-leveldb", "$directory-back")['chunk_records'] === 2, 'ZigriteDB conversion failed');
	}finally{
		exec('rm -rf ' . escapeshellarg($directory) . ' ' . escapeshellarg("$directory-leveldb") . ' ' . escapeshellarg("$directory-back"));
	}
}

$region = new quark\math\collision\CollisionRegion();
$region->setSectionPalette(0, 0, 0, 0, '', chr(quark\math\collision\CollisionRegion::INFO_CUBE));
$region->setSectionPalette(0, 1, 0, 0, '', chr(quark\math\collision\CollisionRegion::INFO_NONE));
$landed = quark\math\collision\CollisionSolver::move($region, new quark\math\AxisAlignedBB(4.2, 16.5, 4.2, 4.8, 18.3, 4.8), 0, -1, 0);
nativeCheck($landed->onGround && $landed->boundingBox->minY === 16.0, 'Native collision failed');

$disk = "\x0a\x00\x00\x03\x01\x00a" . pack('V', 5) . "\x00";
$network = Bedwire\Nbt::transcode($disk, Bedwire\Nbt::BEDROCK, Bedwire\Nbt::NETWORK);
nativeCheck(Bedwire\Nbt::transcode($network, Bedwire\Nbt::NETWORK, Bedwire\Nbt::BEDROCK) === $disk, 'NBT round trip failed');
try{
	Bedwire\Nbt::transcode(substr($disk, 0, -1), Bedwire\Nbt::BEDROCK, Bedwire\Nbt::NETWORK);
	throw new RuntimeException('Truncated NBT was accepted');
}catch(Bedwire\NbtException){
}
nativeCheck(!class_exists(Bedwire\Protocol::class, false), 'ext-bedwire still ships a packet codec');
$options = ['max_sessions' => 2, 'authentication' => false, 'protocol_version' => 1, 'minecraft_version' => '1.0.0'];
for($i = 0; $i < 5; ++$i){
	$server = new Bedwire\Server('127.0.0.1', 0, $options);
	nativeCheck($server->isRunning() && $server->getPort() > 0, 'Native server failed to start');
	$port = $server->getPort();
	$server->stop(100);
	$server->stop(100);
	nativeCheck(!$server->isRunning() && $server->poll() === [], 'Native server failed to stop');
	unset($server);
	$server = new Bedwire\Server('127.0.0.1', $port, $options);
	unset($server);
}
if(PHP_OS_FAMILY === 'Linux'){
	$lan = stream_socket_server('udp://127.0.0.1:0', $error, $message, STREAM_SERVER_BIND);
	nativeCheck($lan !== false, 'Failed to reserve a LAN discovery port');
	$port = (int) substr(strrchr(stream_socket_get_name($lan, false), ':'), 1);
	fclose($lan);
	$server = new Bedwire\Server('127.0.0.1', 0, $options + ['lan_port' => $port]);
	try{
		$before = getrusage();
		usleep(1000000);
		$after = getrusage();
		$cpu = ($after['ru_utime.tv_sec'] - $before['ru_utime.tv_sec']) + ($after['ru_utime.tv_usec'] - $before['ru_utime.tv_usec']) / 1000000;
		$cpu += ($after['ru_stime.tv_sec'] - $before['ru_stime.tv_sec']) + ($after['ru_stime.tv_usec'] - $before['ru_stime.tv_usec']) / 1000000;
		nativeCheck($cpu < 0.25, "Idle LAN discovery consumed {$cpu} CPU seconds");
	}finally{
		$server->stop(100);
	}
}
echo "Native extensions, NBT and server lifecycle OK\n";
