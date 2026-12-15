from dify_plugin import DifyPluginEnv, Plugin

# 只在 Dify 启动插件进程时接管标准输入输出，导入模块不启动服务。
if __name__ == "__main__":
    Plugin(DifyPluginEnv()).run()
