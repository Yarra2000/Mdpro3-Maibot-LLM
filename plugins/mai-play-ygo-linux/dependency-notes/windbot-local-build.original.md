# 从上游 v0x1361 重新编译 Linux WindBot

随包的 `WindBot` 是这么来的。上游源码是 .NET Framework 4.8 的老式 csproj，直接用
`dotnet build` 会因为 `System.Web`、`Mono.Data.Sqlite.dll`、`System.Configuration`
这些 Windows/.NET Framework 依赖失败；下面是已经在 Debian 13 / .NET 8 上跑通的步骤。

## 1. 取源码

```bash
mkdir -p /tmp/windbot-build && cd /tmp/windbot-build
curl -L https://codeload.github.com/IceYGO/windbot/tar.gz/refs/tags/v0x1361 -o windbot.tar.gz
mkdir -p src && tar -xzf windbot.tar.gz -C src --strip-components=1

# v0x1361 只带了 Mono.Data.Sqlite.dll（Windows 预编译），需要 master 的源码版
curl -L https://codeload.github.com/IceYGO/windbot/tar.gz/refs/heads/master -o master.tar.gz
mkdir -p master && tar -xzf master.tar.gz -C master --strip-components=1
cp -a master/ThirdParty/Mono.Data.Sqlite src/ThirdParty/
```

## 2. 改 `Program.cs`（去掉 System.Web 服务端模式）

删掉 `using System.Web;`，把 `if (serverMode) { ... RunAsServer(serverPort); }` 改成：

```csharp
if (serverMode)
{
    Logger.WriteErrorLine("ServerMode is not supported in the Linux build.");
    Environment.Exit(2);
}
```

并删掉整个 `RunAsServer(...)` 方法。`Config.cs` 可以保留 `ConfigurationManager`，
.NET 8 用 NuGet 包 `System.Configuration.ConfigurationManager` 提供。

## 3. 用 SDK 风格 csproj 覆盖

把 `WindBot.csproj` 整个换成：

```xml
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <AssemblyName>WindBot</AssemblyName>
    <RootNamespace>WindBot</RootNamespace>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <DefineConstants>$(DefineConstants);SQLITE_STANDARD</DefineConstants>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <GenerateAssemblyInfo>false</GenerateAssemblyInfo>
    <Nullable>disable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
    <InvariantGlobalization>true</InvariantGlobalization>
    <StartupObject>WindBot.Program</StartupObject>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="**/*.cs" Exclude="BotWrapper/**;obj/**;bin/**;Mono.Data.Sqlite/**" />
  </ItemGroup>
  <ItemGroup>
    <PackageReference Include="System.Configuration.ConfigurationManager" Version="8.0.0" />
    <PackageReference Include="System.Security.Permissions" Version="8.0.0" />
  </ItemGroup>
</Project>
```

要点：

- `SQLITE_STANDARD` 让 `UnsafeNativeMethods` 的 `SQLITE_DLL` 取 `"sqlite3"`，在 Linux
  上解析到 `libsqlite3.so`；同时用标准 API，不依赖 Windows 的 `SQLite.Interop.dll`。
- `InvariantGlobalization=true`：容器里没 `libicu` 也能跑；卡名是 UTF-8 字符串，不受影响。
- 不要开 `PublishTrimmed`：`DecksManager` 用反射扫描 `[Deck(...)]`，裁剪会把卡组脚本裁掉。
- 不要开 `PublishSingleFile`：保持普通目录，方便替换 `Decks/`。

## 4. 发布

```bash
docker run --rm -v /tmp/windbot-build/src:/src -w /src mcr.microsoft.com/dotnet/sdk:8.0 \
  bash -lc 'dotnet publish WindBot.csproj -c Release -r linux-x64 --self-contained true \
    -p:PublishTrimmed=false -o /src/publish'
```

把 `publish/` 整个目录覆盖到 `clients/windbot/`，再补上 `Decks/`、`Dialogs/`、
`cards.cdb`、`LICENSE`，以及 **`libsqlite3.so`**（从 `clients/ygopro/` 复制一份；
.NET 的 `DllImport("sqlite3")` 只会在可执行文件目录/系统路径找，容器里通常没有
不带版本号的 `libsqlite3.so`）。检查 `WindBot.runtimeconfig.json` 里有：

```json
"System.Globalization.Invariant": true
```

## 5. 验收

```bash
cd clients/windbot
./WindBot Name=test Deck=Test Host=127.0.0.1 Port=1 DbPath=../ygopro/cards.cdb
# 期望：WindBot starting... / Decks initialized, N found.
# 连不上 127.0.0.1:1 会自行退出，这是正常的
```

起真房间时，日志里应能看到 `Deck=Blue-Eyes` 之类的名字；如果出现
`Deck 'X' 没在这份 exe 里注册`，说明名字拼错或卡组脚本没编进去。
