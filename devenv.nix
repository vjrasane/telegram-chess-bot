{
  pkgs,
  config,
  ...
}:
{
  packages = with pkgs; [
    cairo
    just
    stockfish
  ];

  enterShell = ''
    source ${config.devenv.state}/venv/bin/activate
  '';

  languages.python = {
    enable = true;
    uv = {
      enable = true;
      sync = {
        enable = true;
        allGroups = true;
      };
    };
    venv.enable = true;
  };
}
